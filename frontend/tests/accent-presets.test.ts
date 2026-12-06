import assert from 'node:assert/strict';
import { test } from 'node:test';
import { ACCENTS } from '../src/lib/appearance.svelte.ts';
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
import { checkInk } from '../src/lib/accent.ts';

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
    const ink = checkInk(a.hex);
    assert.ok(ratio(luminance(a.hex), luminance(ink)) >= 3, `${a.id} mit Haken ${ink}`);
  }
  assert.doesNotMatch(
    readFileSync(new URL('../src/lib/components/shell/AppearanceDialog.svelte', import.meta.url), 'utf8'),
    /color="#fff"/,
  );
});
