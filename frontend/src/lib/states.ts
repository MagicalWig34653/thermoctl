// Gemeinsame Texte und Entscheidungen für Leer-, Lade- und Fehlerzustände (UX-Prüfung 2026-12-05,
// U14, U16, U20, U22). Die Bausteine dazu: `components/states/` (EmptyState, LoadingState, ErrorState).
import { buildVisibleAreas, type ServerNavItem } from './navigation';
import { EMPTY_ROOMS } from './rooms/logic';

export const LOADING_TEXT = 'Wird geladen …';
export const RETRY_LABEL = 'Erneut versuchen';

/** Fehler des Servers (5xx) in Alltagssprache: was passiert ist und was man tun kann. */
export function serverErrorText(status: number): string {
  return (
    `Auf dem Server ist etwas schiefgegangen (Fehler ${status}). Versuche es gleich noch einmal. ` +
    'Klappt es weiterhin nicht, sag der Person, die die Anlage betreut, Bescheid.'
  );
}

/** Antwort, die keine Daten enthält (etwa die HTML-Seite eines vorgeschalteten Proxys). */
export const UNREADABLE_ANSWER_TEXT =
  'Die Antwort des Servers war nicht lesbar. Versuche es gleich noch einmal. ' +
  'Klappt es weiterhin nicht, sag der Person, die die Anlage betreut, Bescheid.';

/** Dasselbe nach einem Schreibaufruf: Die Änderung kann durch sein, also nicht blind wiederholen. */
export const UNREADABLE_WRITE_TEXT =
  'Die Antwort des Servers war nicht lesbar. Ob die Änderung angekommen ist, ist unklar – ' +
  'bitte den Zustand prüfen, bevor du es erneut versuchst.';

// Die Standardsätze, die Webserver und Rahmenwerk bei einem Fehler ohne eigene Meldung schicken.
const GENERIC_SERVER_DETAIL =
  /^(internal server error|interner (server)?fehler|bad gateway|service unavailable|gateway time-?out)\.?$/i;

/** Fehler 4xx ohne eigene Meldung (etwa von einem Proxy) in Alltagssprache. */
export function clientErrorText(status: number): string {
  const rest = 'Bleibt es so, sag der Person, die die Anlage betreut, Bescheid.';
  if (status === 401) return 'Die Sitzung ist abgelaufen. Bitte erneut anmelden.';
  if (status === 403) return 'Dafür fehlt die Berechtigung. Bitte die Person fragen, die die Anlage verwaltet.';
  if (status === 404) {
    return 'Diese Seite oder diesen Eintrag gibt es auf dem Server nicht (Fehler 404). Bleibt es so, sag der Person, die die Anlage betreut, Bescheid.';
  }
  if (status === 413) return `Die Eingabe ist zu groß für den Server (Fehler 413). Kürze sie und versuche es noch einmal.`;
  if (status === 408 || status === 429) {
    return `Der Server ist gerade überlastet oder antwortet zu langsam (Fehler ${status}). Warte einen Moment und versuche es noch einmal.`;
  }
  return `Der Server hat die Anfrage nicht angenommen (Fehler ${status}). ${rest}`;
}

// Englische Standard-Statuszeilen (Reason Phrases), die Webserver und Proxys ohne eigene Meldung senden.
const GENERIC_STATUS_LINE =
  /^(?:bad request|unauthorized|payment required|forbidden|not found|method not allowed|not acceptable|proxy authentication required|request time-?out|conflict|gone|length required|precondition failed|(?:payload|content|request entity) too large|(?:uri|url|request-uri) too (?:long|large)|unsupported media type|(?:requested )?range not satisfiable|expectation failed|i'm a teapot|misdirected request|unprocessable (?:entity|content)|locked|failed dependency|too early|upgrade required|precondition required|too many requests|request header fields too large|unavailable for legal reasons|http \d{3})\.?$/i;

/** Meldung für eine Fehlerantwort ohne eigenen Text: Statuszeile und Standardsätze werden durch
 *  deutsche Alltagssprache ersetzt; eine eigene Meldung des Servers bleibt stehen. */
export function errorDetail(status: number, detail: string | null | undefined): string {
  const text = (detail ?? '').trim();
  if (status >= 500 && (text === '' || GENERIC_SERVER_DETAIL.test(text))) return serverErrorText(status);
  if (status >= 400 && status < 500 && (text === '' || GENERIC_STATUS_LINE.test(text))) return clientErrorText(status);
  return text || `HTTP ${status}`;
}

/** Führt die Navigation dieses Kontos zur Raumliste (dort wird ein Raum angelegt)? */
export function canOpenRoomList(navigation: readonly ServerNavItem[]): boolean {
  return buildVisibleAreas(navigation).some(
    (area) => area.id === 'uebersicht' && area.pages.some((page) => page.id === 'raeume'),
  );
}

export interface EmptyContent {
  title: string;
  text: string;
  actionLabel: string | null;
  actionPath: string | null;
}

const NO_ROOMS_TEXT = {
  wochenplaene:
    'Ein Wochenplan gehört zu einem Raum. Lege zuerst einen Raum an, dann kannst du hier festlegen, wann es warm sein soll.',
  verlauf:
    'Sobald es einen Raum gibt, siehst du hier den Verlauf von Temperatur und Heizzeit.',
} as const;

/** Was `NoRooms` zeigt, bevor es etwas über die Rechte sagen darf: solange die Raumliste lädt oder
 *  nie geantwortet hat, weder die Karte für Konten ohne Recht noch einen Knopf (UX B14). */
export function noRoomsPhase(state: { loaded: boolean; failed: boolean }): 'loading' | 'error' | 'ready' {
  if (state.loaded) return 'ready';
  return state.failed ? 'error' : 'loading';
}

/** Leere Anlage: Titel, Erklärung und – wenn dieses Konto die Raumliste öffnen und Räume anlegen darf – der nächste Schritt. */
export function noRoomsState(
  where: keyof typeof NO_ROOMS_TEXT,
  canOpenRooms: boolean,
  canCreate: boolean,
): EmptyContent {
  const text = NO_ROOMS_TEXT[where];
  return canOpenRooms && canCreate
    ? { title: EMPTY_ROOMS.title, text, actionLabel: EMPTY_ROOMS.action, actionPath: EMPTY_ROOMS.path }
    : {
        // Ohne Raumliste ist nicht zu erkennen, ob es keinen Raum gibt oder keiner freigegeben ist.
        title: 'Noch kein Raum für dein Konto sichtbar',
        text: `${text} Vielleicht ist noch kein Raum angelegt, vielleicht ist keiner für dein Konto freigegeben: Bitte die Person, die die Anlage verwaltet, darum.`,
        actionLabel: null,
        actionPath: null,
      };
}
