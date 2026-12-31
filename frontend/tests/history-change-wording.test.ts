import assert from 'node:assert/strict';
import { test } from 'node:test';

import { changeTypeLabel, temperatureCommas, fieldLabel, fieldValue } from '../src/lib/history/reports.ts';

const CHANGE_TYPES = [
  'control_parameter', 'schedule_point', 'override', 'boost', 'vacation', 'sensor_failure_defaults',
  'sensor_failure_policy', 'fault_notifications', 'override_cancel', 'vacation_cancel', 'force_dry_run',
];

test('every change type has a name in plain words', () => {
  for (const code of CHANGE_TYPES) assert.doesNotMatch(changeTypeLabel(code), /_|^[a-z]/);
  assert.equal(changeTypeLabel('override_cancel'), 'Übersteuerung beendet');
});

test('temperatures get a decimal comma, other dots stay', () => {
  assert.equal(temperatureCommas('Zone „Bad“ (23.5 °C) beendet'), 'Zone „Bad“ (23,5 °C) beendet');
  assert.equal(temperatureCommas('Version 1.2 am 2026-12-27'), 'Version 1.2 am 2026-12-27');
});

test('the fields of an ended override are named and its instant is formatted', () => {
  assert.equal(fieldLabel('cancelled_at'), 'Beendet am');
  assert.match(fieldValue('2026-01-02T10:00:00Z', 'Europe/Berlin'), /02\.01\..*11:00/);
  assert.equal(fieldValue(null, 'Europe/Berlin'), '—');
  assert.equal(fieldValue('auto', 'Europe/Berlin'), 'auto');
});
