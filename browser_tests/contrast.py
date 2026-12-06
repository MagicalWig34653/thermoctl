"""Kontrast eines Textes gegen die erste deckende Fläche dahinter, im echten Browser gemessen.

`page.locator(...).evaluate(TEXT_CONTRAST)` liefert das WCAG-Verhältnis (z. B. 4.5) aus der
berechneten Textfarbe (auch oklch) und dem Hintergrund des nächsten deckenden Vorfahren.
"""

TEXT_CONTRAST = """
(el) => {
  const cv = document.createElement('canvas'); cv.width = cv.height = 1;
  const cx = cv.getContext('2d', { willReadFrequently: true });
  const rgb = (css) => { cx.clearRect(0, 0, 1, 1); cx.fillStyle = '#000'; cx.fillStyle = css;
    cx.fillRect(0, 0, 1, 1); const d = cx.getImageData(0, 0, 1, 1).data;
    return [d[0], d[1], d[2], d[3] / 255]; };
  const lum = (c) => { const f = c.slice(0, 3).map((v) => { v /= 255;
    return v <= 0.03928 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4); });
    return 0.2126 * f[0] + 0.7152 * f[1] + 0.0722 * f[2]; };
  let bg = [255, 255, 255];
  for (let n = el.parentElement; n; n = n.parentElement) {
    const c = rgb(getComputedStyle(n).backgroundColor); if (c[3] >= 0.99) { bg = c; break; }
  }
  const a = lum(rgb(getComputedStyle(el).color)), b = lum(bg);
  return (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05);
}
"""

# Dasselbe für den Fokusrahmen: Verhältnis der Umrissfarbe zur Fläche dahinter. 0, wenn kein
# deckender Umriss ab 2 px gezeichnet wird (ein halbdurchsichtiger Schatten zählt nicht).
OUTLINE_CONTRAST = TEXT_CONTRAST.replace(
    "rgb(getComputedStyle(el).color)", "rgb(getComputedStyle(el).outlineColor)"
).replace(
    "let bg = [255, 255, 255];",
    "const s = getComputedStyle(el);\n"
    "  if (s.outlineStyle === 'none' || parseFloat(s.outlineWidth) < 2\n"
    "      || rgb(s.outlineColor)[3] < 0.99) return 0;\n"
    "  let bg = [255, 255, 255];",
)
