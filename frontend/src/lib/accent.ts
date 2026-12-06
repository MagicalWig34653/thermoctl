export function accentTokens(hex: string, dark: boolean, lightMin = 0) {
  if (!/^#[0-9a-f]{6}$/i.test(hex)) return null;
  const rgb = [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16));
  const lum = (r: number[]) =>
    r
      .map((v) => {
        const x = v / 255;
        return x <= 0.04045 ? x / 12.92 : ((x + 0.055) / 1.055) ** 2.4;
      })
      .reduce((a, v, i) => a + v * [0.2126, 0.7152, 0.0722][i], 0);
  const bg = dark ? 0.012 : 1;
  // Fläche: im Dunkelmodus so weit aufhellen, dass sie sich mit mindestens 3 : 1 vom
  // Hintergrund abhebt (WCAG 1.4.11); der Hellmodus behält den gewählten Wert.
  let fill = [...rgb];
  for (let i = 0; dark && i < 30 && (lum(fill) + 0.05) / (bg + 0.05) < 3; i++) {
    fill = fill.map((v) => Math.round(v * 0.9 + 255 * 0.1));
  }
  // Hellmodus: nur wenn ein Mindestkontrast gegen Weiß verlangt ist (Vorgabefarben mit lightMin),
  // zum Schwarz hin abdunkeln; sonst bleibt der gewählte Wert.
  for (let i = 0; !dark && i < 100 && 1.05 / (lum(fill) + 0.05) < lightMin; i++) {
    fill = fill.map((v) => Math.round(v * 0.99));
  }
  const fillHex = dark || lightMin > 0 ? `#${fill.map((v) => v.toString(16).padStart(2, '0')).join('')}` : hex;
  const l = lum(fill),
    white = 1.05 / (l + 0.05),
    black = (l + 0.05) / 0.05;
  let ink = [...rgb];
  for (let i = 0; i < 30; i++) {
    if (
      (Math.max(lum(ink), bg) + 0.05) / (Math.min(lum(ink), bg) + 0.05) >=
      4.5
    )
      break;
    ink = ink.map((v) => Math.round(v * 0.9 + (dark ? 255 : 0) * 0.1));
  }
  return {
    primary: fillHex,
    foreground: white >= black ? '#ffffff' : '#000000',
    ink: `rgb(${ink.join(' ')})`,
    soft: `color-mix(in srgb, ${hex} ${dark ? '18' : '9'}%, var(--background))`,
  };
}
