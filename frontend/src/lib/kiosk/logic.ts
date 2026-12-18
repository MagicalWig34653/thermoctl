// Reine Logik der Kioskansicht (ohne Svelte, mit node:test prüfbar).

import { formatTemperature } from '../rooms/decimal';
import { formatInstant, istOf } from '../rooms/logic';
import { KioskError } from './client';
import type { KioskRoom } from './types';
import { statusOf, type RoomStatus } from '../status-words';

/** Takt des Nachladens. Wie der HTML-Kiosk: alle 20 Sekunden. */
export const POLL_INTERVAL_MS = 20_000;

export type KioskAction = 'step' | 'boost' | 'cancel' | 'load';

export interface FailureOutcome {
  message: string;
  /** Zugang ungültig: Ansicht sperren, Takt anhalten, keine Anmeldeseite. */
  invalid: boolean;
  /** Danach den Zustand neu lesen, damit die Anzeige die Wahrheit zeigt. */
  refresh: boolean;
}

export const INVALID_TEXT =
  'Dieser Kiosk-Zugang ist nicht mehr gültig. Er wurde widerrufen oder ist abgelaufen. ' +
  'Bitte bei der Verwaltung einen neuen Zugang anfordern.';

const ACTION_LABEL: Record<KioskAction, string> = {
  step: 'Der Sollwert',
  boost: 'Das Vorziehen',
  cancel: 'Das Aufheben',
  load: 'Das Laden',
};

/** Verständlicher Text und Folgeverhalten für einen Fehler. Nichts davon enthält Rohmeldungen
 *  von Netz oder Server, außer dem fachlichen Ablehnungsgrund der Regelung (`rejected`). */
export function describeFailure(error: unknown, action: KioskAction): FailureOutcome {
  if (!(error instanceof KioskError)) {
    return { message: 'Unerwarteter Fehler. Die Anzeige wird neu geladen.', invalid: false, refresh: true };
  }
  const what = ACTION_LABEL[action];
  switch (error.kind) {
    case 'invalid':
      return { message: INVALID_TEXT, invalid: true, refresh: false };
    case 'forbidden':
      return {
        message: `${what} ist für diesen Zugang nicht erlaubt. Die Anzeige wird aktualisiert.`,
        invalid: false,
        refresh: true,
      };
    case 'not_found':
      return {
        message: 'Dieser Raum ist für diesen Zugang nicht mehr verfügbar. Die Anzeige wird aktualisiert.',
        invalid: false,
        refresh: true,
      };
    case 'csrf':
    case 'client':
      return {
        message: 'Der Sicherheitswert dieses Zugangs stimmt nicht. Bitte den Kiosk-Link erneut öffnen.',
        invalid: false,
        refresh: false,
      };
    case 'rejected':
      return { message: error.message, invalid: false, refresh: false };
    case 'setup':
      return { message: 'Die Anlage ist noch nicht fertig eingerichtet.', invalid: false, refresh: false };
    case 'network':
      return {
        message:
          action === 'load'
            ? 'Keine Verbindung zum Server. Es wird weiter versucht.'
            : `Keine Verbindung zum Server. ${what} wurde nicht bestätigt; die Anzeige wird geprüft.`,
        invalid: false,
        refresh: action !== 'load',
      };
    default:
      // 2xx ohne lesbaren Inhalt: weder gescheitert noch ein „Serverfehler 200“.
      if (error.status < 300) {
        return {
          message:
            action === 'load'
              ? 'Die Antwort des Servers war nicht lesbar. Es wird weiter versucht.'
              : 'Die Antwort des Servers war nicht lesbar. Ob die Änderung angekommen ist, ist unklar; die Anzeige wird geprüft.',
          invalid: false,
          refresh: action !== 'load',
        };
      }
      return {
        message: `${what} ließ sich nicht ausführen (Serverfehler ${error.status}). Die Anzeige wird geprüft.`,
        invalid: false,
        refresh: action !== 'load',
      };
  }
}

/** Ersetzt einen Raum anhand seiner Nummer; unbekannte Räume werden nicht hinzugefügt
 *  (die Liste bestimmt der Server beim Lesen). */
export function replaceRoom(rooms: readonly KioskRoom[], updated: KioskRoom): KioskRoom[] {
  return rooms.map((room) => (room.id === updated.id ? updated : room));
}

/** Alter eines Messwerts relativ zu `now` (beides Serverzeit), z. B. „vor 3 Min.“. */
export function ageText(measuredAt: string | null, now: string): string {
  if (measuredAt === null) return 'kein Messwert';
  const diff = Date.parse(now) - Date.parse(measuredAt);
  if (!Number.isFinite(diff)) return 'kein Messwert';
  const minutes = Math.floor(Math.max(diff, 0) / 60_000);
  if (minutes < 1) return 'gerade eben';
  if (minutes < 60) return `vor ${minutes} Min.`;
  const hours = Math.floor(minutes / 60);
  if (hours < 24) return `vor ${hours} Std.`;
  return `vor ${Math.floor(hours / 24)} Tg.`;
}

/** Uhrzeit `HH:MM` in der Zeitzone der Anlage; bei ungültiger Zone in der des Geräts. */
export function clockText(iso: string, timezone: string): string {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return '';
  const options: Intl.DateTimeFormatOptions = { hour: '2-digit', minute: '2-digit' };
  try {
    return new Intl.DateTimeFormat('de-DE', { ...options, timeZone: timezone }).format(date);
  } catch {
    return new Intl.DateTimeFormat('de-DE', options).format(date);
  }
}

/** Text zur laufenden Übersteuerung, z. B. „Übersteuert bis 14:30 Uhr“. Endet sie nicht am Tag von
 *  `now` (Serverzeit), steht der Tag dabei; gleiche Schreibweise wie auf der Raumseite. `now` ist
 *  `null`, wenn die Verbindung fehlt: Die letzte Serverzeit kann dann von gestern sein, also steht
 *  der Tag immer dabei. */
export function overrideText(override: KioskRoom['override'], timezone: string, now: string | null): string | null {
  if (override === null) return null;
  if (override.ends_at === null) return 'Übersteuert, ohne Ende';
  const until = formatInstant(override.ends_at, timezone, new Date(now ?? 0));
  return until === '—' ? 'Übersteuert' : `Übersteuert bis ${until}`;
}

/** Bedeutung des Punkts auf der Kachel (gefüllt, leer, gestrichelt) als Text, nie nur als Form.
 *  „Heizanforderung“ ist die Entscheidung der Regelung, kein gemeldeter Schaltzustand. */
export function heatText(wouldHeat: boolean | null): string {
  if (wouldHeat === true) return 'Heizanforderung';
  if (wouldHeat === false) return 'keine Heizanforderung';
  return 'noch nicht entschieden';
}

/** Actual temperature for tiles and board, by the rule of the room list (`istOf`). */
export function kioskActualTemperature(room: KioskRoom): string | null {
  return istOf({ emergency: room.emergency, temperature_c: room.temperature });
}

/** Shown instead of the reading's age when the sensor failed (no actual temperature). */
export const NO_VALUE_TEXT = 'Kein aktueller Wert';

/** Status für Chip und Kachel, mit den Wörtern der Raumkarte (`status-words.ts`). */
export function kioskStatus(room: KioskRoom): RoomStatus {
  return statusOf({
    emergencyLabel: room.emergency?.stage_label ?? null,
    sensorLabel: room.sensor?.label ?? null,
    temperature: room.temperature,
    setpoint: room.setpoint?.temperature,
    windowOpen: room.window_open,
    windowByTemperature: room.window_open_by_temperature,
    windowAlarm: room.window_alarm,
    modeCode: room.mode_code,
    modeLabel: room.mode_label,
    wouldHeat: room.would_heat,
  });
}

/** Punkt der Kachel; `null` = keiner. Bei „Betriebsart Aus“ ohne Heizanforderung passte der leere
 *  Kreis zu keinem Wort der Legende (Karte E755E4A2). */
export function tileDot(room: KioskRoom): 'on' | 'off' | 'unknown' | null {
  if (room.would_heat) return 'on';
  if (room.mode_code === 'off') return null;
  return room.would_heat === null ? 'unknown' : 'off';
}

/** Zeile unter dem Frostschutzwert (Betriebsart Aus). Ohne verlässlichen Messwert keine Zusage. */
export function frostLine(room: KioskRoom): string {
  const value = `${formatTemperature(room.setpoint.temperature)} °C`;
  if (room.temperature === null || room.sensor !== null || room.emergency !== null) {
    return `Betriebsart Aus, Frostschutz ab ${value} eingestellt`;
  }
  const said = kioskStatus(room).kind === 'off';
  return `Frostschutz hält den Raum auf mindestens ${value}${said ? '' : ' (Betriebsart Aus)'}`;
}

/** Vorlesetext der Kachel. */
export function tileLabel(room: KioskRoom): string {
  const status = kioskStatus(room);
  const dot = tileDot(room);
  const target = room.mode_code === 'off' ? 'Frostschutz' : 'Soll';
  // Der Punkt wird nur genannt, wenn der Status ihn nicht schon sagt.
  const heat = status.kind === 'heating' || status.kind === 'idle' || dot === null || dot === 'unknown' ? '' : `, ${heatText(room.would_heat)}`;
  const value = kioskActualTemperature(room);
  const current = value === null ? 'kein aktueller Wert' : `${formatTemperature(value)} Grad`;
  return `${room.name}: ${current}, ${target} ${formatTemperature(room.setpoint.temperature)} Grad, ${status.label}${heat}. Öffnen.`;
}

/** Die Sperre der Tafel in Alltagssprache (`room.lock` vom Server). Im Notbetrieb steht der Grund schon im
 *  Notbetrieb-Kasten (`room.emergency`); dort bleibt nur, was ein Sollwert dann bewirkt. Aufheben bleibt
 *  möglich, weil die Übersteuerung nach dem Notbetrieb wieder gilt (`domain/emergency_cycle.py` ignoriert
 *  sie nur) – das sagt der Text. */
export function lockView(
  room: KioskRoom,
): { title: string; text: string; override: string | null; where: string; merged: boolean } | null {
  if (!room.lock) return null;
  const merged = room.lock.code === 'notbetrieb' && room.emergency !== null;
  return {
    title: 'Sollwert gesperrt.',
    text: merged ? 'Ein Sollwert würde nichts ändern, bis der Raumfühler wieder einen Wert meldet.' : room.lock.text,
    override: room.lock.code === 'notbetrieb' && room.actions.cancel_override ? 'Eine laufende Übersteuerung lässt sich beenden.' : null,
    where: 'Ändern nur in thermoctl › Raum.',
    merged,
  };
}
