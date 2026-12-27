// Logik der Seite „Zigbee-Netz“ (Karte 1E9E3185): Qualitätsklassen, Drosselung, Nachladen,
// Fehlertexte, Sortierung. Rein und getestet; die Seite zeigt nur an.
import type { Api } from '../api';
import { ApiError } from '../api';
import { toFailure } from '../rooms/logic';
import { AREAS, appPathOf } from '../navigation';
import type { ZigbeeMap, ZigbeeMapSource, ZigbeeMapState, ZigbeeNode, ZigbeeQuality, ZigbeeSummary } from './zigbee-types';

/** Schwellen wie im Server (LQI < 60 schwach, ab 130 gut). Die Klasse je Verbindung kommt vom
 *  Server; diese Werte dienen nur den Knotenwerten und der Legende. */
export const WEAK_BELOW = 60;
export const GOOD_FROM = 130;

export const LQI_NOTE = 'Zigbee2MQTT liefert für die Netzkarte LQI, aber keinen RSSI-Wert.';
export const POLL_INTERVAL_MS = 5000;
/** Nachladen nach einem Abruf ohne Ergebnis: seltener, aber weiter (siehe `pollIntervalMs`). */
export const LATE_POLL_INTERVAL_MS = 15_000;
/** Leere Karte (Zigbee2MQTT hat geantwortet, aber ohne Geräte): Grund und nächster Schritt. */
export const EMPTY_MAP_TEXT =
  'Zigbee2MQTT hat eine Karte ohne Geräte geliefert. Meist sind noch keine Geräte gekoppelt: '
  + 'Geräte in Zigbee2MQTT koppeln und die Karte danach neu abrufen.';

export function createZigbeeClient(api: Api) {
  return {
    map: () => api.get<ZigbeeMap>('/ui-api/zigbee-map'),
    refresh: () => api.post<ZigbeeMap>('/ui-api/zigbee-map/refresh'),
  };
}

export function qualityOfLqi(lqi: number | null): ZigbeeQuality {
  if (lqi === null || lqi < WEAK_BELOW) return 'weak';
  return lqi < GOOD_FROM ? 'fair' : 'good';
}

const QUALITY_LABEL: Record<ZigbeeQuality, string> = { good: 'gut', fair: 'mittel', weak: 'schwach' };
export const qualityLabel = (q: ZigbeeQuality): string => QUALITY_LABEL[q] ?? String(q);

/** Strichart und Dicke je Klasse: Farbenblinde erkennen schwache Verbindungen auch ohne Farbe
 *  (gut: durchgezogen, mittel: gestrichelt, schwach: dick gepunktet). */
export function linkStroke(q: ZigbeeQuality): { dash: string; width: number; cssVar: string } {
  if (q === 'good') return { dash: '', width: 2, cssVar: '--zg-good' };
  if (q === 'fair') return { dash: '8 5', width: 2.5, cssVar: '--zg-fair' };
  return { dash: '2 6', width: 4, cssVar: '--zg-weak' };
}

export const KIND_LABEL: Record<ZigbeeNode['kind'], string> = {
  coordinator: 'Koordinator',
  router: 'Router',
  end_device: 'Endgerät',
};

/** Beschriftung der Raumspalte in der schmalen Ansicht: „Räume:“ nur bei mehreren Räumen, sonst „Raum:“,
 *  auch ohne Raum („Raum: —“). Abnahme Runde 8, Review PR #24. Das Leerzeichen danach setzt die Seite
 *  als Text (Svelte entfernt es am Ende eines Elements), damit es auch im Textinhalt steht. */
export function roomsLabel(count: number): string {
  return count > 1 ? 'Räume:' : 'Raum:';
}

/** Schwächste zuerst: ohne Verbindung ganz vorn, der Koordinator ganz hinten, sonst nach Name. */
export function nodesWeakestFirst(nodes: ZigbeeNode[]): ZigbeeNode[] {
  const key = (n: ZigbeeNode) => (n.kind === 'coordinator' ? Infinity : (n.best_lqi ?? -1));
  return [...nodes].sort((a, b) => {
    const ka = key(a);
    const kb = key(b);
    if (ka !== kb) return ka < kb ? -1 : 1;
    return a.name.localeCompare(b.name, 'de') || (a.id < b.id ? -1 : 1);
  });
}

/** Kleinster Maßstab des Diagramms: Die kleinste Schrift darin (13 Einheiten: Name, Raum, Hinweis,
 *  LQI) bleibt damit bei mindestens 11 CSS-px. Bis dahin wird das Diagramm verkleinert, damit
 *  größere Netze ohne Verschieben in den Rahmen passen; erst darunter wird es seitlich verschiebbar. */
export const DIAGRAM_MIN_SCALE = 11 / 13;

/** Waagrechte Lage im Inhalt eines Scrollbereichs (px), etwa ein Symbol samt Beschriftung. */
export interface Span { x0: number; x1: number }

/** Anfangsausschnitt eines seitlich verschiebbaren Diagramms (`scrollLeft`, alles in px des
 *  Inhalts). Vorrang hat das Koordinatorsymbol (`coordinator`): Es steht ganz im Ausschnitt, wenn es
 *  überhaupt hineinpasst. Dazu kommen die schwachen Knoten (`weak`, je Symbol samt Warnzeichen und
 *  Beschriftung) in der Reihenfolge der Liste (schwächste zuerst); ein Knoten, der mit dem schon
 *  Gezeigten nicht mehr in die Breite passt, wird übersprungen. Unter allen Lagen, die das erfüllen,
 *  gilt die, die am wenigsten von der Mitte auf dem Koordinator abweicht. Ganzzahlig und zur sicheren
 *  Seite gerundet: Ein bündig liegender Rand (etwa 30,6) wird nicht durch Runden angeschnitten. */
export function initialScrollLeft(view: number, content: number, coordinator: Span, weak: Span[]): number {
  const max = Math.max(0, Math.floor(content - view));
  // Ganzzahlige Lagen, in denen [lo, hi] ganz im Ausschnitt [left, left + view] steht.
  const range = (lo: number, hi: number) => [Math.max(0, Math.ceil(hi - view)), Math.min(max, Math.floor(lo))];
  let lo = Infinity;
  let hi = -Infinity;
  for (const s of [coordinator, ...weak]) {
    const [a, b] = range(Math.min(lo, s.x0), Math.max(hi, s.x1));
    if (a > b) continue;
    lo = Math.min(lo, s.x0);
    hi = Math.max(hi, s.x1);
  }
  const [a, b] = range(lo, hi);
  const centered = Math.round((coordinator.x0 + coordinator.x1) / 2 - view / 2);
  return Math.min(b, Math.max(a, centered));
}

/** Ein Scrollbereich, wie ihn `initialAlignment` braucht (im Browser das Element selbst). */
export interface ScrollArea { readonly clientWidth: number; readonly scrollWidth: number; scrollLeft: number }

/** Setzt den Anfangsausschnitt eines Scrollbereichs, sobald er verschiebbar wird: bei der ersten
 *  Messung, in der der Bereich eine Breite hat und seitlich verschiebbar ist — auch wenn das erst
 *  nach einer Größenänderung so ist (erste Messung mit Breite 0, Fenster später schmaler). Schon
 *  1 px Überstand zählt als verschiebbar. Solange er verschiebbar bleibt, wird er danach nicht mehr
 *  gesetzt, auch nicht, nachdem der Nutzer selbst verschoben hat (`userScrolled`) oder eine neue
 *  Karte geladen ist. Passt das Diagramm zwischendurch ganz hinein, setzt der Browser den Ausschnitt
 *  auf 0; wird der Bereich danach wieder verschiebbar (390 → 1280 → 390 px), kommt deshalb der
 *  Anfangsausschnitt erneut (Codex-Kreuzreview Runde 7). `userScrolled` meldet nur echtes
 *  Verschieben durch den Nutzer (`userScrollDetector`), nie ein Scroll-Ereignis allein: Das
 *  Zurücksetzen des Browsers kann erst nach dem erneuten Schmalerwerden ankommen und sähe dann wie
 *  eigenes Verschieben aus (Codex-Nachprüfung Runde 7). `measure` meldet, ob der Bereich
 *  verschiebbar ist. */
export function initialAlignment(el: ScrollArea, target: () => number) {
  let done = false;
  return {
    measure(): boolean {
      const wide = el.clientWidth > 0 && el.scrollWidth > el.clientWidth;
      if (!wide) done = false;
      else if (!done) {
        done = true;
        el.scrollLeft = target();
      }
      return wide;
    },
    userScrolled() {
      done = true;
    },
  };
}

// Nur Tasten, die seitlich verschieben (können); Pfeil hoch/runter verschieben das Diagramm nicht.
const SCROLL_KEYS = new Set(['ArrowLeft', 'ArrowRight', 'PageUp', 'PageDown', 'Home', 'End']);
/** So lange nach Mausrad, Taste oder Loslassen (Zeiger, Finger) gilt ein Scroll-Ereignis als Folge davon. */
export const USER_INPUT_WINDOW_MS = 1000;
/** Um so viel verlängert jedes gezählte Scroll-Ereignis das Fenster (Nachlauf beim Wischen). */
export const SCROLL_SLIDE_MS = 300;

/** Erkennt eigenes Verschieben am Scrollbereich an echter Eingabe statt am Scroll-Ereignis allein:
 *  Ein Scroll-Ereignis zählt (`onUser`), solange ein Zeiger auf dem Bereich gedrückt ist (Ziehen an
 *  der Leiste) oder ein Finger ihn berührt (`touch`, von touchstart bis touchend: Chromium meldet
 *  pointercancel schon zu Beginn des Wischens), oder bis `USER_INPUT_WINDOW_MS` nach Mausrad, einer
 *  seitlichen Verschiebetaste im Bereich (Pfeil links/rechts, Bild auf/ab, Pos1/Ende) oder dem
 *  Loslassen. Jedes gezählte Scroll-Ereignis hält das Fenster noch `SCROLL_SLIDE_MS` offen, so
 *  zählt ein Nachlauf, solange er anhält. Eine Größenänderung des Bereichs (`resized`) schließt
 *  das Fenster sofort: Ein Zurücksetzen durch den Browser kurz nach einer Eingabe ist kein
 *  Verschieben durch den Nutzer. Ein Scrollen durch die Seite selbst oder das Zurücksetzen durch
 *  den Browser zählt nie (Codex-Nachprüfung Runde 7 und zu 69407f26). */
export function userScrollDetector(onUser: () => void, now: () => number = () => performance.now()) {
  let pointerDown = false;
  let touching = false;
  let openUntil = -Infinity;
  const open = () => { openUntil = now() + USER_INPUT_WINDOW_MS; };
  return {
    wheel: open,
    key(key: string) {
      if (SCROLL_KEYS.has(key)) open();
    },
    pointer(down: boolean) {
      if (!down && !pointerDown) return;
      pointerDown = down;
      if (!down) open();
    },
    touch(active: boolean) {
      if (!active && !touching) return;
      touching = active;
      if (!active) open();
    },
    resized() {
      openUntil = -Infinity;
    },
    scroll() {
      const t = now();
      if (!pointerDown && !touching && t > openUntil) return;
      openUntil = Math.max(openUntil, t + SCROLL_SLIDE_MS);
      onUser();
    },
  };
}

/** Vorlesetext des Diagramms (`aria-label`): Zahlen mit Einzahl und Mehrzahl, „Gerät“ statt
 *  „Knoten“ (Abnahme Runde 6, Codex-Kreuzreview Runde 7). */
export function diagramLabel(s: ZigbeeSummary): string {
  const count = (n: number, one: string, many: string) => `${n} ${n === 1 ? one : many}`;
  return `Netzdiagramm mit ${count(s.nodes, 'Gerät', 'Geräten')} und ${count(s.links, 'Verbindung', 'Verbindungen')}, `
    + `${count(s.weak_links, 'schwache Verbindung', 'schwache Verbindungen')}, `
    + `${count(s.weak_nodes, 'schwaches Gerät', 'schwache Geräte')}. Alle Geräte stehen in der Liste darunter.`;
}

/** Woher die Karte stammt (Kopf der Seite). Bei externer Quelle nur der Hostname, nie Zugangsdaten. */
export function sourceText(source: ZigbeeMapSource): string {
  return source.kind === 'external' && source.host
    ? `Quelle: externes Zigbee2MQTT (${source.host})`
    : 'Quelle: Zigbee2MQTT dieser Anlage';
}

// -- Drosselung und Nachladen --------------------------------------------------------------

export function throttleRemainingS(map: ZigbeeMap, nowMs: number, localUntilMs: number | null): number {
  const until = (iso: number | null) => (iso === null || Number.isNaN(iso) ? 0 : Math.max(0, Math.ceil((iso - nowMs) / 1000)));
  const server = map.next_request_at === null ? null : new Date(map.next_request_at).getTime();
  return Math.max(until(server), until(localUntilMs));
}

export function formatRemaining(seconds: number): string {
  const s = Math.max(0, Math.ceil(seconds));
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')} min`;
}

export function canRefresh(map: ZigbeeMap, nowMs: number, localUntilMs: number | null, busy: boolean): boolean {
  if (busy || !map.mqtt_enabled || (map.state === 'requested' && !map.request_timed_out)) return false;
  return throttleRemainingS(map, nowMs, localUntilMs) === 0;
}

/** Takt des Nachladens in ms, `null` = keins. Läuft eine Anfrage, alle 5 s. Nach Ablauf der Wartezeit
 *  (`request_timed_out`, 180 s ohne Antwort) nimmt der Server eine späte Karte weiter an
 *  (`ZigbeeMapState.accept`), und `request_timed_out` endet damit; die Seite lädt deshalb alle 15 s weiter
 *  nach, damit die späte Karte von selbst erscheint, wie der Hinweis sagt. Das gilt, solange der Zustand
 *  anhält, also auch über die Drosselung hinaus, bis eine Antwort kommt oder neu abgerufen wird
 *  (Review PR #24). */
export function pollIntervalMs(state: ZigbeeMapState, timedOut: boolean): number | null {
  if (timedOut) return LATE_POLL_INTERVAL_MS;
  return state === 'requested' ? POLL_INTERVAL_MS : null;
}

/** „Erneut abrufbar in …“ gibt es nicht, solange eine Anfrage wirklich läuft; der Knopf verweist
 *  nur dann per aria-describedby darauf, wenn das Element existiert. */
export function waitHintVisible(map: ZigbeeMap, remainingS: number): boolean {
  return remainingS > 0 && (map.state !== 'requested' || map.request_timed_out);
}

export interface RefreshFailure {
  kind: 'throttled' | 'unavailable' | 'forbidden' | 'other';
  message: string;
  retryAfterS: number | null;
}

/** Fehler von `POST /ui-api/zigbee-map/refresh`. Der Server legt Code und Text bei 429/503 in
 *  `detail` als Objekt ab; der Client reicht den Körper unter `body` durch. */
export function refreshFailure(error: unknown): RefreshFailure {
  if (error instanceof ApiError) {
    const raw = error.body?.detail;
    const detail = raw !== null && typeof raw === 'object' ? (raw as Record<string, unknown>) : {};
    const text = typeof detail.message === 'string' ? detail.message : '';
    if (error.status === 429) {
      const after = typeof detail.retry_after_s === 'number' ? Math.max(0, Math.ceil(detail.retry_after_s)) : null;
      return {
        kind: 'throttled',
        retryAfterS: after,
        message:
          after === null
            ? 'Die Karte wurde gerade erst abgerufen. Bitte später erneut versuchen.'
            : `Die Karte wurde gerade erst abgerufen. Ein neuer Abruf ist in ${formatRemaining(after)} möglich.`,
      };
    }
    if (error.status === 503) {
      return {
        kind: 'unavailable',
        retryAfterS: null,
        message: text || 'Ohne MQTT-Verbindung kann die Karte nicht abgerufen werden.',
      };
    }
    if (error.kind === 'forbidden' && !error.stale) {
      return { kind: 'forbidden', retryAfterS: null, message: 'Zum Abrufen der Karte fehlt die Berechtigung.' };
    }
  }
  return { kind: 'other', retryAfterS: null, message: toFailure(error).message };
}

// -- Anzeige --------------------------------------------------------------------------------

export type Tone = 'ok' | 'neutral' | 'error';

/** Abzeichen im Kopf. Ein Abruf ohne Ergebnis ist ein Fehlerzustand: rot wie „Fehler“, und wie dort
 *  ohne Zusatz, wenn eine ältere Karte zu sehen ist (die nennen „Stand“ und Hinweis; Abnahme Runde 8). */
export function stateBadge(state: ZigbeeMapState, timedOut = false): { text: string; tone: Tone } {
  if (timedOut) return { text: 'Abruf ohne Ergebnis', tone: 'error' };
  switch (state) {
    case 'ok': return { text: 'Aktuell', tone: 'ok' };
    case 'requested': return { text: 'Wird abgerufen', tone: 'neutral' };
    case 'error': return { text: 'Fehler', tone: 'error' };
    default: return { text: 'Keine Karte', tone: 'neutral' };
  }
}

export interface PageNotice {
  tone: 'info' | 'warn' | 'error';
  text: string;
  /** Verweis, der unmittelbar hinter `text` steht, dann `after`. Ein Leerzeichen davor trägt `text` selbst
   *  (vor einer Klammer steht keins). */
  link?: { label: string; to: string; after: string } | null;
  /** Zusatz in kleiner Schrift, etwa der Rohtext von Zigbee2MQTT. */
  detail?: string | null;
}

const MQTT_MISSING =
  'MQTT ist nicht eingerichtet oder nicht verbunden. Ohne MQTT kann thermoctl die Netzkarte nicht bei Zigbee2MQTT anfragen.';
const CONNECTIONS_PATH = appPathOf('/interfaces') ?? '/system/verbindungen';
/** Menüweg zur Seite „Verbindungen“, so wie die Navigation ihn benennt („System & Betrieb › Verbindungen“). */
const CONNECTIONS_LABEL = (() => {
  const [areaId, pageId] = CONNECTIONS_PATH.slice(1).split('/');
  const area = AREAS.find((a) => a.id === areaId);
  const page = area?.pages.find((p) => p.id === pageId);
  return `${area?.label ?? 'System & Betrieb'} › ${page?.label ?? 'Verbindungen'}`;
})();

// Abruf ohne Ergebnis (`request_timed_out`). Sicher ist nur: thermoctl hat die Anfrage über MQTT
// abgeschickt, und nach `REQUEST_WINDOW_S` (180 s, Server) kam weder Karte noch erkannter Fehler
// (eine unbrauchbare Antwort verwirft der Server und endet genauso). Eine Ursache behauptet der
// Hinweis deshalb nicht, er sagt, was zu prüfen ist: Broker und Sammelname der Meldungen, die thermoctl benutzt,
// zeigt „Verbindungen“ im Abschnitt „Zigbee2MQTT“ (bzw. „Zigbee2MQTT (extern)“). Abnahme Runde 8:
// kurz und die Handlung zuerst, welche Karte zu sehen ist, steht zuletzt.
const TIMEOUT_HEAD = 'Kein Ergebnis nach drei Minuten.';
const TIMEOUT_CHECK = 'Prüfen, ob Zigbee2MQTT läuft und Broker und Sammelname der Meldungen wie thermoctl nutzt (';
// Eine späte Karte nimmt der Server weiter an, und die Seite lädt nach Ablauf weiter nach (`pollIntervalMs`).
const TIMEOUT_AGAIN = 'dann erneut abrufen. Kommt die Karte später, erscheint sie hier von selbst.';

const RETRY = 'In ein paar Minuten erneut abrufen. Bleibt der Fehler, das Protokoll von';
/** Code von thermoctl, wenn es eine Antwort über einer Größengrenze verwirft (`TOO_LARGE_CODE`). */
const TOO_LARGE = 'response_too_large';

// Nur eindeutige Formen gelten als Ursache, sonst allgemein (keine Vermutung). Die Beispiele im
// Repository sind nachgebildet, nicht aufgezeichnet (tests/fixtures/zigbee_networkmap/README.md):
// „Coordinator busy“ wie in `fehler.json`. Zeitüberschreitung, sonst nichts:
// - „timed out“ oder „did not respond“;
// - die Wartezeit von zigbee-herdsman (z-stack, `znp.ts`): „SRSP - ZDO - mgmtLqiReq after 6000ms“,
//   also Antworttyp SRSP oder AREQ und dahinter „after <Zahl>ms“; eine Zeitangabe ohne diese
//   Beschreibung („disconnected after 1000ms“) zählt nicht;
// - das Wort „Timeout“, wenn kein weiteres Wort folgt („Timeout“, „Timeout - …“, „timeout (10000ms)“);
//   „Timeout setting is invalid“ oder „Invalid timeout setting“ zählen nicht.
// Wer nicht geantwortet hat, nennt die Seite nicht: „Coordinator scan: Router 0x1234 did not respond“
// nennt den Koordinator, gemeint ist aber ein Router. Der Rohtext steht im Detail.
const COORDINATOR_BUSY = /\bcoordinator\s+(?:is\s+)?busy\b/i;
const TIMED_OUT = /\btimed\s+out\b|\bdid\s+not\s+respond\b|\b(?:SRSP|AREQ)\b.*\bafter\s+\d+\s?ms\b|\btimeout\b(?!\s*\p{L})/iu;

/** Deutscher Satz zum Fehler von Zigbee2MQTT: eindeutig erkannte Rohtexte (Koordinator beschäftigt,
 *  Zeitüberschreitung) mit Ursache, sonst ohne Vermutung. Der Rohtext selbst bleibt nur als Detail. */
function z2mErrorText(raw: string | null): string {
  const head = 'Zigbee2MQTT konnte die Netzkarte nicht erstellen';
  const way = `${RETRY} Zigbee2MQTT prüfen.`;
  if (raw === null) return `${head} und hat keinen Grund genannt. ${way}`;
  if (COORDINATOR_BUSY.test(raw)) return `${head}: Der Koordinator ist gerade beschäftigt. ${way}`;
  if (TIMED_OUT.test(raw)) return `${head}: Bei der Abfrage kam eine Antwort nicht rechtzeitig. ${way}`;
  return `${head}. ${way}`;
}

/** Deutscher Satz zu einem Fehler, den thermoctl selbst erzeugt hat (keine Meldung von Zigbee2MQTT). */
function ownErrorText(code: string | null): string {
  const way = `${RETRY} thermoctl prüfen.`;
  if (code === TOO_LARGE) {
    return 'thermoctl hat die Antwort von Zigbee2MQTT verworfen: Sie ist größer, als thermoctl für eine '
      + 'Netzkarte zulässt (Datenmenge, Zahl der Geräte oder der Verbindungen). Eine gekürzte Karte sähe '
      + `vollständig aus, deshalb übernimmt thermoctl sie nicht. ${way}`;
  }
  return `thermoctl hat die Antwort von Zigbee2MQTT nicht übernommen. ${way}`;
}

/** Hinweis über der Karte. `connections`: Die Person darf „Verbindungen“ öffnen (dann als
 *  Link, sonst nur der Weg in Worten; ohne Angabe nie ein Link). */
export function pageNotice(
  map: ZigbeeMap,
  nowMs: number = Date.now(),
  { connections = false }: { connections?: boolean } = {},
): PageNotice | null {
  if (!map.mqtt_enabled) {
    if (connections) {
      return {
        tone: 'warn',
        text: `${MQTT_MISSING} MQTT wird in den Einstellungen des Servers eingetragen; was eingeschaltet ist und was fehlt, steht unter `,
        link: { label: CONNECTIONS_LABEL, to: CONNECTIONS_PATH, after: ' im Abschnitt „Zigbee2MQTT“.' },
      };
    }
    return {
      tone: 'warn',
      text: `${MQTT_MISSING} Eingerichtet wird MQTT in den Einstellungen des Servers, unter ${CONNECTIONS_LABEL}; diese Seite öffnet nur die Person, die die Anlage verwaltet.`,
    };
  }
  if (map.request_timed_out) {
    const stand = relativeAge(map.taken_at, nowMs);
    // Wie bei „Fehler“: Den Stand nennt die Zeile „Stand: …“ darüber, eine leere ältere Karte keinen Satz.
    const context = !stand ? ' Es liegt noch keine Karte vor.' : map.nodes.length ? ' Angezeigt wird die ältere Karte.' : '';
    const section = `„${map.source.kind === 'external' ? 'Zigbee2MQTT (extern)' : 'Zigbee2MQTT'}“`;
    const head = `${TIMEOUT_HEAD} ${TIMEOUT_CHECK}`;
    // Rot wie das Abzeichen und wie „Fehler“: Der Abruf hat kein Ergebnis gebracht (Abnahme Runde 8).
    if (connections) {
      return {
        tone: 'error', text: head,
        link: { label: CONNECTIONS_LABEL, to: CONNECTIONS_PATH, after: `, Abschnitt ${section}), ${TIMEOUT_AGAIN}${context}` },
      };
    }
    return {
      tone: 'error',
      text: `${head}${CONNECTIONS_LABEL}, Abschnitt ${section}; öffnet nur, wer die Anlage verwaltet), ${TIMEOUT_AGAIN}${context}`,
    };
  }
  if (map.state === 'error') {
    const older = map.nodes.length ? ' Angezeigt wird die ältere Karte.' : '';
    const raw = map.error?.trim() || null;
    const own = map.error_source === 'thermoctl';
    return {
      tone: 'error',
      text: `${own ? ownErrorText(map.error_code) : z2mErrorText(raw)}${older}`,
      detail: raw ? `Meldung von ${own ? 'thermoctl' : 'Zigbee2MQTT'}: ${raw}` : null,
    };
  }
  // Zeitangaben: „bis zu drei Minuten“ ist die feste Wartezeit des Servers (`REQUEST_WINDOW_S`, 180 s),
  // danach meldet die Seite „Abruf ohne Ergebnis“. Keine kürzere Angabe, sonst hält man zwei Minuten
  // Warten schon für einen Fehler (Abnahme Runde 8).
  if (map.state === 'requested') {
    return { tone: 'info', text: 'Die Anfrage läuft: Zigbee2MQTT fragt das Netz ab, thermoctl wartet bis zu drei Minuten. Die Seite lädt selbst nach.' };
  }
  if (map.state === 'none') {
    return {
      tone: 'info',
      text: 'Es gibt noch keine Netzkarte. „Karte neu abrufen“ fragt sie bei Zigbee2MQTT an; thermoctl wartet bis zu drei Minuten auf die Antwort.',
    };
  }
  return null;
}

/** „vor 3 Minuten“ o. ä.; unbekannt oder in der Zukunft ergibt „gerade eben“ bzw. null. */
export function relativeAge(iso: string | null, nowMs: number): string | null {
  if (iso === null) return null;
  const t = new Date(iso).getTime();
  if (Number.isNaN(t)) return null;
  const s = Math.max(0, Math.round((nowMs - t) / 1000));
  if (s < 45) return 'gerade eben';
  const m = Math.round(s / 60);
  if (m < 60) return m === 1 ? 'vor 1 Minute' : `vor ${m} Minuten`;
  const h = Math.round(m / 60);
  if (h < 48) return h === 1 ? 'vor 1 Stunde' : `vor ${h} Stunden`;
  const d = Math.round(h / 24);
  return `vor ${d} Tagen`;
}

export function absoluteTime(iso: string | null): string {
  if (iso === null) return '—';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return '—';
  return new Intl.DateTimeFormat('de-DE', { dateStyle: 'medium', timeStyle: 'short' }).format(d);
}

/** Balkenbreite 0–100 % für einen LQI-Wert. */
export function lqiPercent(lqi: number | null): number {
  if (lqi === null) return 0;
  return Math.round((Math.min(255, Math.max(0, lqi)) / 255) * 100);
}
