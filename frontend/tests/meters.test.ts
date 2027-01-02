import assert from 'node:assert/strict';
import { test } from 'node:test';
import {
  ago,
  cutoffDays,
  inputNumber,
  kindLabel,
  lastReception,
  receptionLine,
  retentionLabel,
  withCurrent,
  readingText,
} from '../src/lib/meters/logic.ts';

const NOW = new Date('2026-05-01T12:00:00Z');

test('a counter value is shown with a decimal comma and entered without separators', () => {
  assert.equal(readingText('1184.5'), '1.184,500 m³');
  assert.equal(inputNumber('1184.500'), '1184,500');
  assert.equal(inputNumber(null), '');
});

test('age in words', () => {
  assert.equal(ago('2026-05-01T11:59:40Z', NOW), 'gerade eben');
  assert.equal(ago('2026-05-01T11:56:00Z', NOW), 'vor 4 Minuten');
  assert.equal(ago('2026-05-01T09:00:00Z', NOW), 'vor 3 Stunden');
  assert.equal(ago('2026-04-28T12:00:00Z', NOW), 'vor 3 Tagen');
});

test('reception in everyday words', () => {
  assert.equal(receptionLine('good', '2026-05-01T11:56:00Z', NOW), 'Empfang gut · vor 4 Minuten');
  assert.equal(receptionLine('weak', null, NOW), 'Empfang schwach');
  assert.equal(receptionLine('none', null, NOW), 'Noch kein neuer Wert');
  assert.equal(receptionLine('none', '2026-04-28T12:00:00Z', NOW), 'Kein Empfang · vor 3 Tagen');
});

test('last reception is the newest of all meters', () => {
  assert.equal(lastReception([null, '2026-05-01T10:00:00Z', '2026-05-01T11:00:00Z']), '2026-05-01T11:00:00Z');
  assert.equal(lastReception([null]), null);
});

test('kinds, retention periods and cutoff days', () => {
  assert.equal(kindLabel('hot_water'), 'Warmwasser');
  assert.equal(retentionLabel(1095), '3 Jahre');
  assert.equal(retentionLabel(365), '1 Jahr');
  assert.equal(retentionLabel(45), '45 Tage');
  assert.deepEqual(withCurrent([30, 90], 45), [30, 45, 90]);
  assert.deepEqual(withCurrent([30, 90], 30), [30, 90]);
  assert.equal(cutoffDays(2).length, 29);
  assert.equal(cutoffDays(4).length, 30);
});
