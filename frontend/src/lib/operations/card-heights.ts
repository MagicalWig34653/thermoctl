// Höhen der Platzhalter auf „Verbindungen“. Wie hoch die Karten werden, hängt von der Einrichtung
// ab; gemerkt werden deshalb die Höhen des letzten Besuchs in dieser Fensterbreite (nur Zahlen).
// Beim ersten Besuch gelten die gemessenen Höhen einer frischen Anlage bei 390 bzw. 1280 px.
const KEY = 'thermoctl.verbindungen.kartenhoehen';
const ONE_COLUMN = [506, 242, 210, 330, 282, 574, 338, 342];
const TWO_COLUMNS = [422, 422, 262, 262, 442, 442, 290, 290];
const TWO_COLUMNS_FROM = 1024; // Tailwind `lg`

type Store = Pick<Storage, 'getItem' | 'setItem'>;

export function placeholderHeights(width: number, store: () => Store): number[] {
  try {
    const saved = JSON.parse(store().getItem(KEY) ?? 'null');
    if (saved?.width === width && Array.isArray(saved.heights) && saved.heights.length > 0 && saved.heights.every(Number.isFinite)) {
      return saved.heights;
    }
  } catch {
    // Speicher gesperrt oder unlesbar: Standardhöhen.
  }
  return width >= TWO_COLUMNS_FROM ? TWO_COLUMNS : ONE_COLUMN;
}

export function rememberHeights(width: number, heights: number[], store: () => Store): void {
  try {
    store().setItem(KEY, JSON.stringify({ width, heights }));
  } catch {
    // Ohne Speicher bleibt es bei den Standardhöhen.
  }
}
