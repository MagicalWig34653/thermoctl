// Gemeinsame Texte und Entscheidungen für Leer-, Lade- und Fehlerzustände (UX-Prüfung 2026-12-05,
// U14, U16, U20, U22). Die Bausteine dazu: `components/states/` (EmptyState, LoadingState, ErrorState).
import { buildVisibleAreas, type ServerNavItem } from './navigation';

export const LOADING_TEXT = 'Wird geladen …';
export const RETRY_LABEL = 'Erneut versuchen';

/** Fehler des Servers (5xx) in Alltagssprache: was passiert ist und was man tun kann. */
export function serverErrorText(status: number): string {
  return (
    `Auf dem Server ist etwas schiefgegangen (Fehler ${status}). Versuche es gleich noch einmal. ` +
    'Klappt es weiterhin nicht, sag der Person, die die Anlage betreut, Bescheid.'
  );
}

// Die Standardsätze, die Webserver und Rahmenwerk bei einem Fehler ohne eigene Meldung schicken.
const GENERIC_SERVER_DETAIL =
  /^(internal server error|interner (server)?fehler|bad gateway|service unavailable|gateway time-?out)\.?$/i;

/** Meldung für eine Fehlerantwort: bei 5xx ersetzt der deutsche Text die Standardsätze und
 *  leere Meldungen; eine eigene Meldung des Servers bleibt stehen. */
export function errorDetail(status: number, detail: string | null | undefined): string {
  const text = (detail ?? '').trim();
  if (status >= 500 && (text === '' || GENERIC_SERVER_DETAIL.test(text))) return serverErrorText(status);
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

/** Leere Anlage: Titel, Erklärung und – wenn dieses Konto die Raumliste öffnen darf – der nächste Schritt. */
export function noRoomsState(where: keyof typeof NO_ROOMS_TEXT, canOpenRooms: boolean): EmptyContent {
  const text = NO_ROOMS_TEXT[where];
  return canOpenRooms
    ? { title: 'Noch keine Räume angelegt', text, actionLabel: 'Ersten Raum anlegen', actionPath: '/uebersicht/raeume' }
    : {
        title: 'Noch keine Räume angelegt',
        text: `${text} Bitte die Person, die die Anlage verwaltet, einen Raum anzulegen oder dir einen freizugeben.`,
        actionLabel: null,
        actionPath: null,
      };
}
