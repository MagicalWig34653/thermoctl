import assert from 'node:assert/strict';
import { test } from 'node:test';
import { plainNumber, rangeLine } from '../src/lib/devices/channel-draft';

test('Bediengeräte: der Bereich des Servers statt vierstelliger Grenzen', () => {
  assert.equal(rangeLine({ values: [], range_text: '5 bis 30 °C' }), '5 bis 30 °C');
});
test('Bediengeräte: Auswahlwerte vor dem Bereich', () => {
  assert.equal(rangeLine({ values: ['off', 'heat'], range_text: null }), 'off, heat');
});
test('Bediengeräte: nichts statt des technischen Typs', () => {
  assert.equal(rangeLine({ values: [], range_text: null }), null);
});
test('Bediengeräte: die Schrittweite so, wie man sie eintippt', () => {
  assert.equal(plainNumber('0.50'), '0,5');
  assert.equal(plainNumber('1.00'), '1');
  assert.equal(plainNumber('10'), '10');
  assert.equal(plainNumber(null), '');
});
