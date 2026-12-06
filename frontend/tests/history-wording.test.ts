import assert from 'node:assert/strict';
import { test } from 'node:test';
import { TECHNICAL, TENANT } from '../src/lib/history/wording.ts';

// Zusicherungen, die vorher am serverseitigen Diagramm (`zone_history_chart.py`, entfernt) hingen:
// Die Beschriftungen behaupten nichts, was die Daten nicht belegen.

function texts(value: unknown): string[] {
  if (typeof value === 'string') return [value];
  if (Array.isArray(value)) return value.flatMap(texts);
  if (value && typeof value === 'object') return Object.values(value).flatMap(texts);
  return [];
}

test('technische Fassung: der Sollwert vor der Absenkung heißt nirgends „Zeitplan“', () => {
  // Die Spalte folgt auch Übersteuerung, Urlaub, Abwesenheit und Betriebsart Aus.
  for (const text of texts(TECHNICAL)) {
    assert.ok(!/zeitplan/i.test(text), text);
  }
});

test('Wohnungssicht: keine Aussage über eine Wirkung im Raum', () => {
  const forbidden = /geheizt|beheizt|erwärmt|wurde warm|wärmer|schaltet/i;
  for (const text of texts(TENANT)) {
    assert.ok(!forbidden.test(text), text);
  }
});

test('beide Fassungen benennen dieselben Reihen', () => {
  assert.deepEqual(Object.keys(TENANT.names), Object.keys(TECHNICAL.names));
  assert.deepEqual(Object.keys(TENANT.short), Object.keys(TECHNICAL.short));
  assert.deepEqual(Object.keys(TENANT.descriptions), Object.keys(TECHNICAL.descriptions));
});

test('nur die Wohnungssicht trägt die Erklärung, nur sie sagt „Grad“ statt „K“', () => {
  assert.equal(TECHNICAL.help, null);
  assert.ok(TENANT.help && TENANT.help.bullets.length > 0);
  assert.equal(TECHNICAL.kUnit, 'K');
  assert.equal(TENANT.kUnit, 'Grad');
});
