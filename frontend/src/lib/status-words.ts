// Ein Ding, ein Wort: die Statuswörter eines Raums für Raumkarte und Kiosk (Karte 7F06CDBB).
// Beide Ansichten haben eigene Serververträge; sie reichen nur ihre Werte hier herein.

import { compareDecimal } from './rooms/decimal';

export type RoomStatusKind = 'emergency' | 'sensor' | 'window' | 'off' | 'heating' | 'idle' | 'unknown';

export interface RoomStatus {
  kind: RoomStatusKind;
  label: string;
  /** Warnzustand (Notbetrieb, Störung, Fenster): wird auffälliger gezeichnet. */
  attention: boolean;
}

export const VIRTUAL_WINDOW_LABEL = 'vermutlich offen (Temperaturverlauf)';

export interface RoomFacts {
  /** Stufenwort des Servers (`RESIDENT_STAGE_LABELS`), sonst `null`. */
  emergencyLabel: string | null;
  /** Zustand des Fühlers, wenn er nicht in Ordnung ist. */
  sensorLabel: string | null;
  temperature: string | null;
  setpoint: string;
  windowOpen: boolean;
  windowByTemperature: boolean;
  windowAlarm: boolean;
  modeCode: string;
  modeLabel: string;
  wouldHeat: boolean | null;
}

type WindowFacts = Pick<RoomFacts, 'windowOpen' | 'windowByTemperature' | 'windowAlarm'>;

/** Zustand eines Fensters ohne das Wort „Fenster“ (Zeile der Raumseite). Der Alarm heißt überall „vergessen“. */
export function windowValue(room: WindowFacts): string | null {
  if (room.windowByTemperature) return room.windowAlarm ? `vergessen · ${VIRTUAL_WINDOW_LABEL}` : VIRTUAL_WINDOW_LABEL;
  if (room.windowAlarm) return 'vergessen';
  return room.windowOpen ? 'offen' : null;
}

export function windowWord(room: WindowFacts): string | null {
  const value = windowValue(room);
  return value === null ? null : `Fenster ${value}`;
}

/** Reihenfolge: Notbetrieb vor Fühler vor Fenster vor Betriebsart „Aus“ vor Heizanforderung.
 *  „Heizanforderung“ ist eine Entscheidung der Regelung, kein gemeldeter Schaltzustand.
 *  „Im Ziel“ nur, wenn der Messwert den Sollwert erreicht; ohne Heizanforderung darunter
 *  (Hysterese, Mindestdauer) heißt es wörtlich „Keine Heizanforderung“. */
export function statusOf(room: RoomFacts): RoomStatus {
  if (room.emergencyLabel !== null) return { kind: 'emergency', label: room.emergencyLabel, attention: true };
  if (room.sensorLabel !== null) return { kind: 'sensor', label: `Fühler: ${room.sensorLabel}`, attention: true };
  if (room.temperature === null) return { kind: 'sensor', label: 'Kein Messwert', attention: true };
  const window = windowWord(room);
  if (window !== null) return { kind: 'window', label: window, attention: true };
  if (room.modeCode === 'off') return { kind: 'off', label: `Betriebsart ${room.modeLabel}`, attention: false };
  if (room.wouldHeat === null) return { kind: 'unknown', label: 'Noch nicht entschieden', attention: false };
  if (room.wouldHeat) return { kind: 'heating', label: 'Heizanforderung', attention: false };
  const reached = (compareDecimal(room.temperature, room.setpoint) ?? -1) >= 0;
  return { kind: 'idle', label: reached ? 'Im Ziel' : 'Keine Heizanforderung', attention: false };
}

// Zustandswörter einer Schnittstelle (Verbindungen, Matter-Abschnitt, Karte 4FD7E1C2).
export type ConnectionTone = 'ok' | 'neutral' | 'warn' | 'error';

const CONNECTION_STATES: Record<string, { text: string; tone: ConnectionTone }> = {
  running: { text: 'Läuft', tone: 'ok' },
  configured: { text: 'Eingerichtet', tone: 'neutral' },
  off: { text: 'Ausgeschaltet', tone: 'neutral' },
  // Adresse oder Zugangsdaten fehlen, oder die Gegenstelle antwortet nicht. Bewusst nicht „Nicht
  // verbunden“: der Befund daneben kann „Verbunden, aber …“ heißen.
  missing: { text: 'Nicht bereit', tone: 'warn' },
  starting: { text: 'Startet', tone: 'neutral' },
  stopped: { text: 'Gestoppt', tone: 'warn' },
  error: { text: 'Fehler', tone: 'error' },
};

export function connectionState(state: string): { text: string; tone: ConnectionTone } {
  return CONNECTION_STATES[state] ?? { text: state, tone: 'warn' };
}

export const CONNECTION_BADGE_CLASS: Record<ConnectionTone, string> = {
  ok: 'bg-emerald-600/15 text-emerald-800 dark:text-emerald-300',
  neutral: '',
  warn: 'bg-amber-500/15 text-amber-900 dark:text-amber-200',
  error: 'bg-destructive/15 text-destructive-ink',
};
