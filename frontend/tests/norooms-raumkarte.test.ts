// Karten 488418A4 / 4306AC92: „—“ ohne Einheit (B11), neutraler Lade- und Fehlerzustand der leeren Anlage
// (B14), ein Titel und ein Ziel für „Ersten Raum anlegen“ (B16).
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { hasTemperature } from '../src/lib/rooms/decimal.ts';
import { EMPTY_ROOMS } from '../src/lib/rooms/logic.ts';
import { noRoomsPhase, noRoomsState } from '../src/lib/states.ts';

test('B11: nur ein echter Wert trägt eine Einheit', () => {
  assert.equal(hasTemperature('21.5'), true);
  assert.equal(hasTemperature(null), false);
  assert.equal(hasTemperature(undefined), false);
  assert.equal(hasTemperature('kaputt'), false);
});

test('B14: solange die Raumliste lädt oder scheitert, gibt es keine Aussage zu den Rechten', () => {
  assert.equal(noRoomsPhase({ loaded: false, failed: false }), 'loading');
  assert.equal(noRoomsPhase({ loaded: false, failed: true }), 'error');
  assert.equal(noRoomsPhase({ loaded: true, failed: false }), 'ready');
  // Ein späterer Fehler beim Nachladen verwirft die vorhandene Antwort nicht.
  assert.equal(noRoomsPhase({ loaded: true, failed: true }), 'ready');
});

test('B16: Startseite und Wochenpläne nennen dasselbe, und der Knopf führt in beiden Fällen in den Dialog', () => {
  const state = noRoomsState('wochenplaene', true, true);
  assert.equal(state.title, EMPTY_ROOMS.title);
  assert.equal(state.actionLabel, EMPTY_ROOMS.action);
  assert.equal(state.actionPath, EMPTY_ROOMS.path);
  assert.match(EMPTY_ROOMS.path, /\?neu=1$/);
});
