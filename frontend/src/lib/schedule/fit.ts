// Beschriftung eines Zeitbereichs: die längste Stufe, die ganz hineinpasst, nie abgeschnitten.
// Gemessen statt geschätzt, weil Modusnamen frei wählbar sind. Die Stufen blendet das CSS am
// Element über `data-fit` aus (0 Name + Temperatur, 1 Temperatur, 2 Kurzform „17°“, 3 nur Farbe). Ohne Temperatur
// behält Stufe 1 den Namen, die Kurzform ist dann der Anfangsbuchstabe.

export const FIT_LEVELS = 4;

/** Setzt `data-fit` neu, sobald sich Breite, Schrift oder (über den Parameter) der Text ändern. */
export function fitLabel(node: HTMLElement, _text: string) {
  const fit = () => {
    for (let level = 0; level < FIT_LEVELS; level++) {
      node.dataset.fit = String(level);
      if (node.scrollWidth <= node.clientWidth) return;
    }
  };
  const observer = new ResizeObserver(fit);
  observer.observe(node);
  void document.fonts?.ready.then(fit);
  // Der Parameter ändert sich vor dem neuen Zeichnen nicht zwingend: erst danach messen.
  return { update: () => queueMicrotask(fit), destroy: () => observer.disconnect() };
}
