// Vertrag `GET /ui-api/zigbee-map` (Karte 1E9E3185). Die Daten stammen aus der Netzkarte von
// Zigbee2MQTT (`bridge/request/networkmap`, Typ `raw`); RSSI liefert Zigbee2MQTT dort nicht, nur LQI.
export type ZigbeeMapState = 'none' | 'requested' | 'ok' | 'error';
export type ZigbeeNodeKind = 'coordinator' | 'router' | 'end_device';
export type ZigbeeQuality = 'good' | 'fair' | 'weak';

export interface ZigbeeNode {
  id: string;
  name: string;
  kind: ZigbeeNodeKind;
  network_address: number | null;
  manufacturer: string | null;
  model: string | null;
  last_seen: string | null;
  depth: number | null;
  best_lqi: number | null;
  weak: boolean;
  hint: string | null;
  device_id: number | null;
  rooms: string[];
}

export interface ZigbeeLink {
  source: string;
  target: string;
  lqi: number;
  lqi_forward: number | null;
  lqi_reverse: number | null;
  quality: ZigbeeQuality;
  depth: number | null;
}

export interface ZigbeeSummary {
  nodes: number;
  routers: number;
  end_devices: number;
  links: number;
  weak_links: number;
  weak_nodes: number;
}

/** Quelle der Karte: Zigbee2MQTT dieser Anlage oder ein externer Broker (nur Hostname). */
export interface ZigbeeMapSource {
  kind: 'local' | 'external';
  host: string | null;
}

export interface ZigbeeMap {
  mqtt_enabled: boolean;
  source: ZigbeeMapSource;
  state: ZigbeeMapState;
  taken_at: string | null;
  requested_at: string | null;
  next_request_at: string | null;
  min_interval_s: number;
  error: string | null;
  /** Wer `error` erzeugt hat: Zigbee2MQTT (Rohtext, kann fehlen) oder thermoctl selbst (etwa
   *  „Antwort zu groß“: die Antwort wurde verworfen); `null` ohne Fehler. */
  error_source: 'zigbee2mqtt' | 'thermoctl' | null;
  /** Fester Code eigener Fehler von thermoctl (`response_too_large`: eine Größengrenze überschritten);
   *  die Seite erkennt den Fehler daran, nie am Wortlaut von `error`. Sonst `null`. */
  error_code: string | null;
  /** true: Anfrage älter als 180 s ohne neuere Antwort; `state` bleibt dann `ok`, die Karte ist die alte. */
  request_timed_out: boolean;
  summary: ZigbeeSummary;
  nodes: ZigbeeNode[];
  links: ZigbeeLink[];
}
