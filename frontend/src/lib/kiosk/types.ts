// Antwortformen von `/kiosk-api` (thermoctl/web/kiosk_api.py). Temperaturen bleiben
// Zeichenketten wie überall in der Oberfläche; Zeitangaben sind ISO-8601 mit Zeitzone.

export interface KioskActions {
  setpoint: boolean;
  boost: boolean;
  cancel_override: boolean;
}

export interface KioskRoom {
  id: number;
  name: string;
  mode_label: string;
  /** Code der Betriebsart (`off`, `auto`, …); `mode_label` ist ihr Anzeigename. */
  mode_code: string;
  temperature: string | null;
  measured_at: string | null;
  /** Nur gesetzt, wenn der Messwert nicht in Ordnung ist. */
  sensor: { code: string; label: string } | null;
  sensor_stuck: boolean;
  setpoint: { temperature: string; reason: string };
  would_heat: boolean | null;
  /** Wirksamer Fensterzustand der Regelung; unbekannt gilt als zu. */
  window_open: boolean;
  window_open_by_temperature: boolean;
  window_alarm: boolean;
  override: { ends_at: string | null; temperature: string | null } | null;
  /** `stage`: Code der Stufe (`ersatzquelle`, `notbetrieb`, `rueckkehrpruefung`).
   *  `stage_label`: kurzes Wort der Stufe für die Kachel (`RESIDENT_STAGE_LABELS`: „Notbetrieb“, „Fühler ohne Wert, Ersatz misst“ …). */
  emergency: { stage: string; stage_label: string; headline: string; detail: string } | null;
  /** Sperre der Tafel (`domain.remote_control.adjustment_lock`): „Aus“ oder Notbetrieb; `text` ist Alltagssprache vom Server. */
  lock: { code: 'off' | 'notbetrieb'; text: string } | null;
  actions: KioskActions;
}

export interface KioskState {
  now: string;
  timezone: string;
  rooms: KioskRoom[];
}
