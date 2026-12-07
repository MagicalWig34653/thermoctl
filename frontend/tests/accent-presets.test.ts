import assert from 'node:assert/strict';
import { test } from 'node:test';
import { ACCENTS, presetTokens } from '../src/lib/appearance.svelte.ts';
import { accentTokens } from '../src/lib/accent.ts';

test('die Auswahl hat 20 verschiedene, gültige Akzentfarben mit Gelb', () => {
  assert.equal(ACCENTS.length, 20);
  assert.equal(new Set(ACCENTS.map((a) => a.id)).size, 20);
  assert.equal(new Set(ACCENTS.map((a) => a.hex)).size, 20);
  assert.ok(ACCENTS.some((a) => a.id === 'gelb'));
  for (const a of ACCENTS) {
    for (const dark of [false, true]) {
      const tokens = accentTokens(a.hex, dark);
      assert.ok(tokens, `${a.id} ist keine gültige Farbe`);
      // Schrift auf der Akzentfläche: Gelb bekommt Schwarz, Dunkles Weiß.
      assert.match(tokens.foreground, /^#(ffffff|000000)$/);
    }
  }
  assert.equal(accentTokens('#eab308', false)?.foreground, '#000000');
});

// Abnahme f-f42c7263 B1/B2: Flächen- und Hakenkontrast (WCAG 1.4.11, mindestens 3 : 1).
import { readFileSync } from 'node:fs';

const channel = (v: number) => ((v /= 255) <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4);
function luminance(css: string): number {
  const rgb = css.startsWith('#')
    ? [1, 3, 5].map((i) => parseInt(css.slice(i, i + 2), 16))
    : (css.match(/\d+/g) ?? []).slice(0, 3).map(Number);
  return 0.2126 * channel(rgb[0]) + 0.7152 * channel(rgb[1]) + 0.0722 * channel(rgb[2]);
}
const ratio = (a: number, b: number) => (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05);

test('B1: im Dunkelmodus hebt sich jede Akzentfläche mit mindestens 3 : 1 vom Hintergrund ab', () => {
  const low: string[] = [];
  for (const a of ACCENTS) {
    const t = accentTokens(a.hex, true)!;
    const r = ratio(luminance(t.primary), 0.012);
    if (r < 3) low.push(`${a.id} ${r.toFixed(2)}`);
    // Schrift auf der (ggf. aufgehellten) Fläche bleibt lesbar.
    const fg = t.foreground === '#ffffff' ? 1 : 0;
    assert.ok(ratio(luminance(t.primary), fg) >= 4.5, `${a.id}: Schrift auf der Fläche`);
  }
  assert.deepEqual(low, []);
});

test('B1: der Hellmodus behält den gewählten Wert unverändert', () => {
  for (const a of ACCENTS) assert.equal(accentTokens(a.hex, false)!.primary, a.hex);
});

test('B2: der Auswahlhaken hebt sich auf jedem Akzent mit mindestens 3 : 1 ab', () => {
  for (const a of ACCENTS) {
    for (const dark of [false, true]) {
      const t = presetTokens(a.hex, dark)!;
      assert.ok(ratio(luminance(t.primary), luminance(t.foreground)) >= 3, `${a.id} (${dark ? 'dunkel' : 'hell'}) mit Haken ${t.foreground}`);
    }
  }
  assert.doesNotMatch(
    readFileSync(new URL('../src/lib/components/shell/AppearanceDialog.svelte', import.meta.url), 'utf8'),
    /color="#fff"/,
  );
});

// Abnahme f-f42c7263 Runde 2 (B1 Rest, B7): Farbfeld im Dialog und Hellmodus.

const DIALOG_DARK = 0.0028; // oklch(0.141 0.005 285.8), Dialoggrund und Hintergrund im Dunkeln

test('B1 Rest: das Farbfeld im Dunkelmodus zeigt die aufgehellte Fläche und hebt sich mit mindestens 3 : 1 vom Dialoggrund ab', () => {
  for (const a of ACCENTS) {
    const r = ratio(luminance(presetTokens(a.hex, true)!.primary), DIALOG_DARK);
    assert.ok(r >= 3, `${a.id} ${r.toFixed(2)}`);
  }
  const dialog = readFileSync(new URL('../src/lib/components/shell/AppearanceDialog.svelte', import.meta.url), 'utf8');
  assert.doesNotMatch(dialog, /background-color=\{a\.hex\}/);
});

test('B7: Hellmodus-Flächen von Purpur, Himmelblau und Koralle sind nicht schlechter als vor U15', () => {
  // Kontrast gegen Weiß mit den Werten vor U15 (#a855f7, #0ea5e9, #f97316).
  const before = { purpur: '#a855f7', himmelblau: '#0ea5e9', koralle: '#f97316' };
  for (const [id, old] of Object.entries(before)) {
    const a = ACCENTS.find((x) => x.id === id)!;
    const now = ratio(luminance(presetTokens(a.hex, false)!.primary), 1);
    assert.ok(now >= ratio(luminance(old), 1) - 0.005, `${id}: ${now.toFixed(2)} statt ${ratio(luminance(old), 1).toFixed(2)}`);
  }
});

test('B7: alle übrigen Hellmodus-Flächen bleiben der gewählte Wert', () => {
  for (const a of ACCENTS.filter((x) => !['purpur', 'himmelblau', 'koralle'].includes(x.id))) {
    assert.equal(presetTokens(a.hex, false)!.primary, a.hex);
  }
});

test('B7: auch die Flächen im Hellmodus und Dunkelmodus bleiben (OKLab) mindestens 0,075 auseinander', () => {
  const ok = (hex: string) => {
    const [r, g, b] = [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16) / 255).map((v) => (v <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4));
    const l = Math.cbrt(0.4122214708 * r + 0.5363325363 * g + 0.0514459929 * b);
    const m = Math.cbrt(0.2119034982 * r + 0.6806995451 * g + 0.1073969566 * b);
    const s = Math.cbrt(0.0883024619 * r + 0.2817188376 * g + 0.6299787005 * b);
    return [0.2104542553 * l + 0.793617785 * m - 0.0040720468 * s, 1.9779984951 * l - 2.428592205 * m + 0.4505937099 * s, 0.0259040371 * l + 0.7827717662 * m - 0.808675766 * s];
  };
  const close: string[] = [];
  for (const dark of [false, true]) {
    const fills = ACCENTS.map((a) => ({ id: a.id, c: ok(presetTokens(a.hex, dark)!.primary) }));
    for (let i = 0; i < fills.length; i++)
      for (let j = i + 1; j < fills.length; j++) {
        const d = Math.hypot(...fills[i].c.map((v, k) => v - fills[j].c[k]));
        if (d < 0.075) close.push(`${dark ? 'dunkel' : 'hell'} ${fills[i].id}/${fills[j].id} ${d.toFixed(3)}`);
      }
  }
  assert.deepEqual(close, []);
});
