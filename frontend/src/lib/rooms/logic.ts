// Reine Darstellungslogik der Raumansichten (ohne Svelte, mit node:test geprüft).
// Keine Fachregel: Sollwert, Entscheidung, Rechte und Tagesverlauf kommen fertig vom Server.

import { OFFLINE_WRITE_MESSAGE } from '../connection';
import { ApiError } from '../api';
import { serverErrorText } from '../states';
import { roleLabel } from '../cluster-role';
import { statusOf, windowValue, type RoomStatus } from '../status-words';
import { parseTemperatureInput, sameTemperature } from './decimal';
import type { Actions, Actuation, DaySegment, ModeSetpoint, Room, RoomDetail } from './types';

// -- Zeit ----------------------------------------------------------------------------------

function safeZone(timeZone: string): string | undefined {
  try {
    new Intl.DateTimeFormat('de-DE', { timeZone });
    return timeZone;
  } catch {
    return undefined;
  }
}

/** Zeitpunkt in der Zeitzone der Anlage (vom Server geliefert), nicht der des Browsers.
 *  Heute: nur die Uhrzeit, sonst mit Wochentag und Datum. */
export function formatInstant(iso: string | null, timeZone: string, now: Date = new Date()): string {
  if (iso === null) return '—';
  const moment = new Date(iso);
  if (Number.isNaN(moment.getTime())) return '—';
  const zone = safeZone(timeZone);
  const day = (d: Date) =>
    new Intl.DateTimeFormat('de-DE', { timeZone: zone, year: 'numeric', month: '2-digit', day: '2-digit' }).format(d);
  const clock = new Intl.DateTimeFormat('de-DE', { timeZone: zone, hour: '2-digit', minute: '2-digit' }).format(moment);
  if (day(moment) === day(now)) return `${clock} Uhr`;
  const date = new Intl.DateTimeFormat('de-DE', {
    timeZone: zone,
    weekday: 'short',
    day: '2-digit',
    month: '2-digit',
  }).format(moment);
  return `${date}, ${clock} Uhr`;
}

/** „vor 5 Min.“ aus dem vom Server gelieferten Alter. */
export function formatAge(seconds: number | null): string {
  if (seconds === null) return 'noch kein Messwert';
  if (seconds < 60) return 'gerade eben';
  const minutes = Math.floor(seconds / 60);
  if (minutes < 60) return `vor ${minutes} Min.`;
  const hours = Math.floor(minutes / 60);
  if (hours < 48) return `vor ${hours} Std.`;
  return `vor ${Math.floor(hours / 24)} Tagen`;
}

/** Reines Datum `2026-10-16` als `16.10.2026` (ohne Zeitzonenrechnung). */
export function formatIsoDay(iso: string): string {
  return iso.split('-').reverse().join('.');
}

/** 390 wird zu „06:30“; 1440 zu „24:00“. */
export function formatMinute(minute: number): string {
  const m = Math.max(0, Math.min(1440, Math.round(minute)));
  return `${String(Math.floor(m / 60)).padStart(2, '0')}:${String(m % 60).padStart(2, '0')}`;
}

/** Breite und Lage eines Tagesabschnitts in Prozent des Tages. */
export function segmentBox(segment: DaySegment): { left: number; width: number } {
  const start = Math.max(0, Math.min(1440, segment.start_minute));
  const end = Math.max(start, Math.min(1440, segment.end_minute));
  return { left: (start / 1440) * 100, width: ((end - start) / 1440) * 100 };
}

/** `now_fraction` des Servers heißt so, ist aber ein Prozentwert (0 bis 100, nicht 0 bis 1). */
export function nowPercent(nowFraction: number): number {
  if (!Number.isFinite(nowFraction)) return 0;
  return Math.max(0, Math.min(100, nowFraction));
}

// -- Zustand eines Raums ---------------------------------------------------------------------

/** Leerzustand der Startseite. Die Oberfläche sagt überall „Raum“ (Menü „Räume“, „Raum anlegen“);
 *  „Zone“ ist ein Wort der Technik und taucht auf dem Einstiegsweg nicht auf (UX U21). */
export const EMPTY_ROOMS = {
  title: 'Noch kein Raum eingerichtet',
  text: 'Ein Raum hat einen eigenen Sollwert und wird einzeln geregelt. Ohne mindestens einen gibt es nichts zu regeln.',
  action: 'Ersten Raum anlegen',
  /** Ziel des Knopfs auf der Startseite und in Wochenplänen/Verlauf: die Raumliste mit offenem Anlegedialog. */
  path: '/uebersicht/raeume?neu=1',
} as const;

/** Neutraler Hinweis bei veraltetem Messwert: der Effekt, nicht die Ursache (kein Gerät, kein Sensorcode). */
export const STALE_MEASUREMENT_NOTICE = 'Messwert möglicherweise nicht aktuell – die Heizung regelt weiter.';

/** Zweite Zeile der Raumkarte im Notbetrieb: nur, wo sie mehr sagt als das Kennzeichen
 *  (Notsollwert des Thermostats, Fußbodentakt). Ersatzfühler und Rückkehrprüfung stehen schon oben. */
export function cardEmergencyLine(emergency: Room['emergency']): string | null {
  if (emergency?.stage !== 'notbetrieb' || emergency.headline === 'Notbetrieb aktiv') return null;
  return emergency.headline;
}

export function windowStatusLabel(sensor: Room['sensor']): string {
  const value = windowValue({
    windowOpen: sensor.window_open === true,
    windowByTemperature: sensor.window_open_by_temperature,
    windowAlarm: sensor.window_alarm,
  });
  return value ?? (sensor.window_open === null ? 'unbekannt' : 'geschlossen');
}

export function virtualWindowHeating(room: Room): string | null {
  if (!room.sensor.window_open_by_temperature) return null;
  if (room.virtual_window_heating_exempt) return 'Ein offenes Fenster schaltet die Heizung hier nicht ab.';
  if (room.sensor.status_code !== 'ok') return 'Ohne aktuelle Raumtemperatur wirkt der Kontakt nicht auf die Heizung.';
  if (!room.sensor.window_open) return 'Die Heizung regelt vorerst unverändert.';
  if (room.decision?.outcome_code === 'fenster_offen') return 'Heizung wegen des Fensters aus.';
  if (room.decision?.outcome_code === 'frostschutz_trotz_fenster_offen') {
    return 'Der Frostschutz fordert weiter Wärme an.';
  }
  if (room.decision === null) return 'Regelentscheidung steht aus.';
  return room.decision.would_heat ? 'Die Heizung fordert weiter Wärme an.' : 'Derzeit keine Heizanforderung.';
}

/** Hinweis auf der Raumseite. Zeigt das Kennzeichen oben schon das Fenster, genügt die Wirkung. */
export function virtualWindowNotice(room: Room, badgeShowsWindow: boolean): string | null {
  const heating = virtualWindowHeating(room);
  if (heating === null || badgeShowsWindow) return heating;
  return `Fenster ${windowStatusLabel(room.sensor)}. ${heating}`;
}

/** Status für Karte und Raumseite, mit den Wörtern des Kiosks (`status-words.ts`).
 *  In der Wohnungssicht (`tenant`) ist ein veralteter Messwert keine Störung der Karte: Er steht
 *  als neutraler Hinweis daneben (`measurementLine`), die Entscheidung bleibt sichtbar. */
export function roomStatus(room: Room, tenant = false): RoomStatus {
  const neutralStale = tenant && room.measurement_stale && room.temperature_c !== null;
  const sensor = room.sensor;
  return statusOf({
    emergencyLabel: room.emergency?.stage_label ?? null,
    sensorLabel: neutralStale || (sensor?.status_code ?? 'ok') === 'ok' ? null : sensor.status_label,
    temperature: room.temperature_c,
    setpoint: room.setpoint?.temperature_c,
    windowOpen: sensor?.window_open === true,
    windowByTemperature: sensor?.window_open_by_temperature,
    windowAlarm: sensor?.window_alarm,
    modeCode: room.operating_mode?.code,
    modeLabel: room.operating_mode?.label,
    wouldHeat: room.decision?.would_heat ?? null,
  });
}

/** Zeile unter der Ist-Temperatur. Wohnungssicht und veralteter Wert: neutraler Hinweis statt
 *  Gerätezustand. Sonst wie bisher: Alter der Messung bzw. der Zustand des Fühlers. */
export function measurementLine(room: Room, tenant = false): { text: string; problem: boolean } {
  const stage = room.emergency?.stage;
  if (stage === 'notbetrieb') return { text: 'Kein aktueller Wert (Notbetrieb)', problem: true };
  if (stage === 'ersatzquelle') return { text: `Ersatz misst (${formatAge(room.measured_age_seconds)})`, problem: true };
  if (stage === 'rueckkehrpruefung') {
    return { text: `Fühler wieder da, wird geprüft (${formatAge(room.measured_age_seconds)})`, problem: true };
  }
  if (room.temperature_c === null) return { text: room.sensor.status_label, problem: true };
  if (tenant && room.measurement_stale) {
    return { text: `${STALE_MEASUREMENT_NOTICE} (${formatAge(room.measured_age_seconds)})`, problem: false };
  }
  const ok = room.sensor.status_code === 'ok';
  return { text: `${ok ? 'Messung' : room.sensor.status_label} ${formatAge(room.measured_age_seconds)}`, problem: !ok };
}

/** Liegt der wirksame Sollwert neben dem geplanten (Übersteuerung, Urlaub, Betriebsart)? */
export function plannedDiffers(room: Room): boolean {
  const planned = room.decision?.planned_setpoint_c ?? null;
  if (planned === null) return false;
  return !sameTemperature(planned, room.setpoint.temperature_c);
}

// -- Suche und Filter ------------------------------------------------------------------------

export type RoomFilter = 'all' | 'heating' | 'override' | 'attention';

export const FILTERS: readonly { id: RoomFilter; label: string }[] = [
  { id: 'all', label: 'Alle' },
  { id: 'heating', label: 'Heizt' },
  { id: 'override', label: 'Übersteuert' },
  { id: 'attention', label: 'Störung' },
];

export function filterRooms(rooms: readonly Room[], query: string, filter: RoomFilter): Room[] {
  const needle = query.trim().toLocaleLowerCase('de');
  return rooms.filter((room) => {
    if (needle && !room.name.toLocaleLowerCase('de').includes(needle)) return false;
    const status = roomStatus(room);
    switch (filter) {
      case 'heating':
        // Ohne Notfallstufe gelesen: Ein Raum auf Ersatzfühler heizt weiter.
        return roomStatus({ ...room, emergency: null }).kind === 'heating';
      case 'override':
        return room.override !== null;
      case 'attention':
        return status.attention || room.emergency !== null;
      default:
        return true;
    }
  });
}

// -- Anlagenstatus: drei getrennte Zustände ---------------------------------------------------

export interface ActuationRow {
  id: 'armed' | 'sending' | 'role';
  title: string;
  value: string;
  tone: 'ok' | 'warn' | 'neutral';
  help: string;
}

/** Gespeicherte Freigabe, Sendefreigabe und Primärrolle sind getrennte Tatsachen;
 *  keine davon folgt aus einer anderen. */
export function actuationRows(actuation: Actuation): ActuationRow[] {
  return [
    {
      id: 'armed',
      title: 'Gespeicherte Freigabe',
      value: actuation.control_armed ? 'Scharf gestellt' : 'Nicht freigegeben (Trockenlauf)',
      tone: actuation.control_armed ? 'ok' : 'neutral',
      help: 'control_armed',
    },
    {
      id: 'sending',
      title: 'Sendefreigabe (MQTT und Meross)',
      value: actuation.sending_allowed ? 'Beim Start freigegeben' : 'Beim Start nicht freigegeben',
      tone: actuation.sending_allowed ? 'ok' : actuation.control_armed ? 'warn' : 'neutral',
      help: 'sending_allowed',
    },
    {
      id: 'role',
      title: 'Primärrolle',
      value: roleLabel(actuation).value,
      tone: roleLabel(actuation).tone,
      help: 'cluster_standby',
    },
  ];
}

export function actuationHeadline(actuation: Actuation): { text: string; tone: 'ok' | 'warn' | 'neutral' } {
  switch (actuation.state) {
    case 'live':
      return { text: 'Die Anlage schaltet.', tone: 'ok' };
    case 'armed_restart_missing':
      return { text: 'Freigabe gespeichert, aber der Neustart fehlt – es wird noch nichts geschaltet.', tone: 'warn' };
    default:
      return { text: 'Trockenlauf – es wird nichts geschaltet.', tone: 'neutral' };
  }
}

// -- Aktionen --------------------------------------------------------------------------------

export interface ActionUi {
  /** Bedienelement zeigen. Nur Darstellung: der Server prüft jede Aktion erneut. */
  show: boolean;
  /** Gezeigt, aber gerade nicht bedienbar; `reason` erklärt, warum. */
  disabled: boolean;
  reason: string | null;
}

export interface RoomActionsUi {
  step: ActionUi;
  createOverride: ActionUi;
  cancelOverride: ActionUi;
  jumpNext: ActionUi;
  modeSetpoints: ActionUi;
  operatingMode: ActionUi;
}

const hidden: ActionUi = { show: false, disabled: true, reason: null };
const on: ActionUi = { show: true, disabled: false, reason: null };
const off = (reason: string): ActionUi => ({ show: true, disabled: true, reason });

/** Aus den Aktionsflags des Servers und dem Raumzustand wird der Zustand der Bedienelemente.
 *  Ein fehlendes Flag blendet aus, setzt aber nichts durch; ein gesetztes Flag erlaubt nichts,
 *  was der Server nicht auch prüft. */
export function roomActionsUi(room: RoomDetail | Room, nextSwitchAvailable: boolean): RoomActionsUi {
  const a: Actions = room.actions;
  const switchedOff = room.operating_mode.code === 'off';

  let step = hidden;
  if (a.edit_setpoint_step) {
    if (switchedOff) step = off('Betriebsart „Aus“: der Raum hält den Frostschutz.');
    else if (room.override) step = off('Eine Übersteuerung läuft – erst beenden, dann den Sollwert ändern.');
    else if (room.setpoint.mode_id === null) step = off('Gerade gilt kein Temperaturmodus, dessen Sollwert sich ändern ließe.');
    else step = on;
  }

  let createOverride = hidden;
  if (a.override) {
    createOverride = room.override ? off('Es läuft bereits eine Übersteuerung.') : switchedOff ? off('Betriebsart „Aus“.') : on;
  }

  let jumpNext = hidden;
  if (a.jump_next) {
    jumpNext = !nextSwitchAvailable ? off('Für diesen Raum gibt es keine nächste Phase.') : switchedOff ? off('Betriebsart „Aus“.') : on;
  }

  return {
    step,
    createOverride,
    cancelOverride: a.cancel_override && room.override ? on : hidden,
    jumpNext,
    modeSetpoints: a.edit_mode_setpoints ? on : hidden,
    operatingMode: a.set_operating_mode ? on : hidden,
  };
}

// -- Fehler ----------------------------------------------------------------------------------

export type FailureKind =
  | 'validation'
  | 'conflict'
  | 'forbidden'
  | 'not_found'
  | 'session'
  | 'network'
  | 'server';

export interface Failure {
  kind: FailureKind;
  message: string;
  /** Feld, an dem der Server den Fehler festmacht (`temperature_c`, `end`, `duration_minutes` …). */
  field: string | null;
  /** Serverseitiger Fehlercode, z. B. `override_running`. */
  code: string | null;
  /** Schreibaufruf mit offenem Ausgang: keine oder keine lesbare Antwort. */
  unclear?: boolean;
}

/** Netzfehler beim Schreiben: Ob die Änderung ankam, ist unklar. Beim Lesen wurde nichts geändert. */
export const NETWORK_WRITE_MESSAGE =
  'Der Server ist nicht erreichbar. Ob die Änderung angekommen ist, ist unklar – bitte den Zustand prüfen, bevor du es erneut versuchst.';
export const NETWORK_READ_MESSAGE =
  'Der Server ist nicht erreichbar. Es wurde nichts geändert. Sobald die Verbindung wieder steht, lässt sich die Seite neu laden.';

/** Bildet jeden Fehler eines Aufrufs auf einen sichtbaren Zustand ab. Der Servertext wird
 *  übernommen (er ist für Menschen geschrieben); das Raster darunter entscheidet nur über
 *  Art und Ton. Es gibt keine automatische Wiederholung. */
export function toFailure(error: unknown, mode: 'read' | 'write' = 'write'): Failure {
  if (error instanceof ApiError) {
    // Offline wird gar nicht erst gesendet: nichts ist offen.
    if (error.kind === 'network' && error.message === OFFLINE_WRITE_MESSAGE) {
      return { kind: 'network', message: OFFLINE_WRITE_MESSAGE, field: null, code: null, unclear: false };
    }
    // 'http' mit 2xx wirft die API nur, wenn die Antwort nicht lesbar war.
    const unclear = mode === 'write' && (error.kind === 'network' || (error.kind === 'http' && error.status < 300));
    const base = { message: error.message, field: error.field, code: error.code, unclear };
    if (error.kind === 'unauthorized' || error.stale) {
      return { ...base, kind: 'session', message: 'Die Sitzung ist abgelaufen. Bitte erneut anmelden – die Eingabe wurde nicht gesendet.' };
    }
    if (error.kind === 'network') {
      return {
        ...base,
        kind: 'network',
        message: mode === 'read' ? NETWORK_READ_MESSAGE : NETWORK_WRITE_MESSAGE,
      };
    }
    if (error.kind === 'client') return { ...base, kind: 'server' };
    if (error.kind === 'forbidden') return { ...base, kind: 'forbidden', message: error.message || 'Dafür fehlt die Berechtigung.' };
    if (error.status === 404) return { ...base, kind: 'not_found' };
    if (error.status === 409) return { ...base, kind: 'conflict' };
    if (error.status === 422) return { ...base, kind: 'validation' };
    return { ...base, kind: 'server', message: error.message || serverErrorText(error.status) };
  }
  return { kind: 'server', message: 'Unerwarteter Fehler.', field: null, code: null };
}

/** Der Server nennt das Temperaturfeld je nach Weg `temperature_c` (Eingabeprüfung der API) oder
 *  `temperatur` (Domänenprüfung des Bereichs); beides meint dieselbe Eingabe. */
export function isTemperatureField(field: string | null): boolean {
  return field === 'temperature_c' || field === 'temperatur';
}

/** Fehler, bei denen die Seite neu gelesen werden sollte (der Zustand hat sich geändert). */
export function shouldReload(failure: Failure): boolean {
  return !!failure.unclear || failure.kind === 'conflict' || failure.kind === 'not_found' || failure.kind === 'forbidden';
}

// -- Temperaturen je Modus: ein Speichern für den ganzen Block ------------------------------

export interface ModeSetpointPlan {
  /** Zu sendende Werte (Punkt als Dezimaltrenner), in der Reihenfolge der Modi. */
  changes: { modeId: number; value: string }[];
  /** Felder mit ungültiger Eingabe; ist eines dabei, wird nichts gesendet. */
  invalid: { modeId: number; message: string }[];
}

/** Weicht der Entwurf eines Felds in „Temperaturen je Modus“ vom gespeicherten Wert ab?
 *  Ungültige Eingaben zählen als Änderung (sie sind offen), ein leeres Feld ohne
 *  gespeicherten Wert nicht. Daran hängt die Markierung offener Felder (Abnahme B3). */
export function modeDraftChanged(stored: string | null, draft: string | undefined): boolean {
  if (draft === undefined) return false;
  if (draft.trim() === '') return stored !== null;
  const parsed = parseTemperatureInput(draft);
  return !parsed.ok || !sameTemperature(parsed.value, stored);
}

const listNames = (names: readonly string[]) =>
  names.length > 1 ? `${names.slice(0, -1).join(', ')} und ${names.at(-1)}` : (names[0] ?? '');

/** Teilfehler beim Speichern des Blocks: welche Modi ankamen und welche nicht. `unsaved` beginnt
 *  mit dem fehlgeschlagenen; blieb dessen Antwort aus (`unclear`), ist sein Stand unbekannt. */
export function partialSaveMessage(saved: readonly string[], unsaved: readonly string[], unclear: boolean): string {
  const open = unclear ? unsaved.slice(1) : unsaved;
  const parts = [`${listNames(saved)} gespeichert`];
  if (unclear) parts.push(`${unsaved[0]} unklar`);
  if (open.length) parts.push(`${listNames(open)} nicht`);
  return `${parts.join(', ')}.`;
}

/** Sammelt die geänderten Felder des Blocks „Temperaturen je Modus“. Ein unverändert
 *  zurückgetippter Wert wird nicht gesendet; bei einer ungültigen Eingabe bleibt `changes`
 *  leer, damit nicht die Hälfte gespeichert wird (Karte 9FE0676D). */
export function modeSetpointChanges(
  modes: readonly ModeSetpoint[],
  drafts: Readonly<Record<number, string | undefined>>,
): ModeSetpointPlan {
  const changes: ModeSetpointPlan['changes'] = [];
  const invalid: ModeSetpointPlan['invalid'] = [];
  for (const mode of modes) {
    const draft = drafts[mode.mode_id];
    if (draft === undefined) continue;
    const parsed = parseTemperatureInput(draft);
    if (!parsed.ok) invalid.push({ modeId: mode.mode_id, message: parsed.message });
    else if (!sameTemperature(parsed.value, mode.temperature_c)) changes.push({ modeId: mode.mode_id, value: parsed.value });
  }
  return { changes: invalid.length ? [] : changes, invalid };
}


// -- Sensor und Regelentscheidung auf der Technik-Seite (UX U19) -------------------------------

/** Meldet der Fühler nichts mehr, gilt für Sensor-Karte und Regelentscheidung dieselbe Aussage wie
 *  im Notbetrieb-Hinweis: Der Gerätestatus „In Ordnung“ allein darf ihm nicht widersprechen. */
function inEmergency(room: Room): boolean {
  return room.emergency?.stage === 'notbetrieb';
}

const STAGE_SENSOR_TEXT: Record<string, string> = {
  notbetrieb: 'Meldet keinen Wert (Notbetrieb)',
  ersatzquelle: 'Meldet keinen Wert, Ersatz misst',
  rueckkehrpruefung: 'Meldet wieder, wird geprüft',
};

/** Ist-Wert für die große Anzeige: Im Notbetrieb gibt es keinen aktuellen (der letzte gehört nicht
 *  als Zahl neben „Meldet keinen Wert“). Ersatzquelle und Rückkehrprüfung messen weiter. */
export function istOf(room: Room): string | null {
  return inEmergency(room) ? null : room.temperature_c;
}

export function sensorPanel(room: Room): { status: string; problem: boolean; stuck: 'ja' | 'nein' | null } {
  const staged = room.emergency ? STAGE_SENSOR_TEXT[room.emergency.stage] : undefined;
  if (staged) return { status: staged, problem: true, stuck: null };
  const ok = room.sensor.status_code === 'ok';
  return { status: room.sensor.status_label, problem: !ok, stuck: room.sensor.stuck ? 'ja' : 'nein' };
}

export function decisionPanel(room: Room): { result: string; reason: string; decidedAt: string } | null {
  if (!room.decision) return null;
  if (inEmergency(room)) {
    return {
      result: 'Feste Schaltzeiten statt Sollwert',
      reason: 'Notbetrieb: Ohne Messwert wird nicht nach dem Sollwert geregelt.',
      decidedAt: room.decision.decided_at,
    };
  }
  return {
    result: room.decision.would_heat ? 'Heizanforderung' : 'Keine Heizanforderung',
    reason: room.decision.reason,
    decidedAt: room.decision.decided_at,
  };
}
