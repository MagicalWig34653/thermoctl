import assert from 'node:assert/strict';
import { test } from 'node:test';
import { lockView } from '../src/lib/kiosk/logic';
import type { KioskRoom } from '../src/lib/kiosk/types';

const room = (extra: Partial<KioskRoom>): KioskRoom =>
  ({
    id: 1, name: 'Küche', mode_label: 'Aus', mode_code: 'off', temperature: '20.5', measured_at: null,
    sensor: null, sensor_stuck: false, setpoint: { temperature: '16.0', reason: 'Frostschutz' },
    would_heat: null, window_open: false, window_open_by_temperature: false, window_alarm: false,
    override: null, emergency: null, lock: null,
    actions: { setpoint: false, boost: false, cancel_override: false },
    ...extra,
  }) as KioskRoom;

test('ohne Sperre kein Hinweis', () => {
  assert.equal(lockView(room({})), null);
});

test('Aus: Grund vom Server und der Weg zum Ändern', () => {
  const v = lockView(room({ lock: { code: 'off', text: 'Die Heizung ist ausgeschaltet.' } }));
  assert.equal(v?.text, 'Die Heizung ist ausgeschaltet.');
  assert.equal(v?.where, 'Ändern nur in thermoctl › Raum.');
  assert.equal(v?.merged, false);
  assert.equal(v?.override, null);
});

test('Aus: kein Satz über Aufheben, die Tafel zeigt dort den Knopf nicht', () => {
  const v = lockView(
    room({ lock: { code: 'off', text: 'x' }, actions: { setpoint: false, boost: false, cancel_override: true } }),
  );
  assert.equal(v?.override, null);
});

test('Notbetrieb: ein Kasten mit dem Notbetrieb-Hinweis, Aufheben wird erklärt', () => {
  const v = lockView(
    room({
      lock: { code: 'notbetrieb', text: 'lang' },
      emergency: { stage_label: 'Notbetrieb', headline: 'h', detail: 'd' },
      actions: { setpoint: false, boost: false, cancel_override: true },
    }),
  );
  assert.equal(v?.merged, true);
  assert.doesNotMatch(v?.text ?? '', /Schaltzeit|Temperaturfühler/);
  assert.equal(v?.override, 'Eine laufende Übersteuerung lässt sich beenden.');
});
