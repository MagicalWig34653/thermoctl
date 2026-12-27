import assert from 'node:assert/strict';
import { test } from 'node:test';
import { bestUnit, formatDuration, outOfRange, toSeconds, toUnit, withoutSecondsSuffix } from '../src/lib/operations/duration';
import { timeZoneOptions } from '../src/lib/operations/timezones';

test('a duration is shown in the largest unit without a remainder', () => {
  assert.equal(bestUnit('300'), 'minutes');
  assert.equal(bestUnit('90'), 'seconds');
  assert.equal(bestUnit('7200'), 'hours');
  assert.equal(bestUnit('172800'), 'days');
  assert.equal(bestUnit('0'), 'seconds');
  assert.equal(bestUnit(''), 'seconds');
  assert.equal(formatDuration('30'), '30 Sekunden');
  assert.equal(formatDuration('86400'), '1 Tag');
  assert.equal(formatDuration('5400'), '90 Minuten');
});

test('typing in a unit stores seconds, and anything else goes to the server unchanged', () => {
  assert.equal(toSeconds('5', 'minutes'), '300');
  assert.equal(toSeconds('1,5', 'hours'), '5400');
  assert.equal(toSeconds('0,1', 'minutes'), '6');
  assert.equal(toSeconds('abc', 'minutes'), 'abc');
  assert.equal(toSeconds('', 'days'), '');
  assert.equal(toUnit('90', 'minutes'), '1,5');
  assert.equal(toUnit('abc', 'minutes'), 'abc');
});

test('labels and limits', () => {
  assert.equal(withoutSecondsSuffix('Regelzyklus (Sekunden)'), 'Regelzyklus');
  assert.equal(withoutSecondsSuffix('Hysterese (K)'), 'Hysterese (K)');
  assert.equal(outOfRange('10', '30', '600'), true);
  assert.equal(outOfRange('60', '30', '600'), false);
  assert.equal(outOfRange('abc', '30', '600'), false);
});

test('time zones: familiar names first, a stored unknown zone is never replaced', () => {
  const { common, other } = timeZoneOptions('Mars/Olympus', ['Europe/Berlin', 'America/New_York']);
  assert.deepEqual(common[0], { value: 'Europe/Berlin', label: 'Deutschland (Berlin)' });
  assert.deepEqual(other, [
    { value: 'America/New_York', label: 'America/New York' },
    { value: 'Mars/Olympus', label: 'Mars/Olympus' },
  ]);
});
