// Ein Ding, ein Wort: Raumkarte und Kiosk nennen denselben Zustand gleich (Karte 7F06CDBB).
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { kioskStatus } from '../src/lib/kiosk/logic.ts';
import type { KioskRoom } from '../src/lib/kiosk/types.ts';
import { connectionState } from '../src/lib/status-words.ts';
import { roomStatus, windowStatusLabel } from '../src/lib/rooms/logic.ts';
import type { Room } from '../src/lib/rooms/types.ts';

interface Case {
  name: string;
  expected: string;
  temperature?: string;
  mode?: [string, string];
  wouldHeat?: boolean | null;
  open?: boolean;
  virtual?: boolean;
  alarm?: boolean;
  sensor?: string;
}

const CASES: Case[] = [
  { name: 'Betriebsart Aus', expected: 'Betriebsart Aus', mode: ['off', 'Aus'] },
  { name: 'offene Entscheidung', expected: 'Noch nicht entschieden', wouldHeat: null },
  { name: 'Heizanforderung', expected: 'Heizanforderung', wouldHeat: true },
  { name: 'unter Sollwert ohne Anforderung', expected: 'Keine Heizanforderung', wouldHeat: false, temperature: '19.9' },
  { name: 'am Sollwert', expected: 'Im Ziel', wouldHeat: false, temperature: '21.0' },
  { name: 'Fenster offen', expected: 'Fenster offen', open: true },
  { name: 'virtuelles Fenster', expected: 'Fenster vermutlich offen (Temperaturverlauf)', open: true, virtual: true },
  { name: 'virtuelles Fenster ohne Wirkung', expected: 'Fenster vermutlich offen (Temperaturverlauf)', virtual: true },
  { name: 'virtuelles Fenster mit Alarm', expected: 'Fenster vergessen · vermutlich offen (Temperaturverlauf)', virtual: true, alarm: true },
  { name: 'vergessenes Fenster', expected: 'Fenster vergessen', open: true, alarm: true },
  { name: 'Fühlerstörung', expected: 'Fühler: Veraltet', sensor: 'Veraltet' },
];

for (const c of CASES) {
  test(`Raumkarte und Kiosk: ${c.name} heißt „${c.expected}“`, () => {
    const [code, label] = c.mode ?? ['auto', 'Automatik'];
    const wouldHeat = c.wouldHeat === undefined ? true : c.wouldHeat;
    const temperature = c.temperature ?? '20.0';
    const window = { window_open_by_temperature: c.virtual ?? false, window_alarm: c.alarm ?? false };
    const card = {
      operating_mode: { code, label },
      temperature_c: temperature,
      measurement_stale: false,
      sensor: { status_code: c.sensor ? 'veraltet' : 'ok', status_label: c.sensor ?? 'In Ordnung', window_open: c.open ?? false, ...window },
      setpoint: { temperature_c: '21.00' },
      decision: wouldHeat === null ? null : { would_heat: wouldHeat },
      emergency: null,
    } as unknown as Room;
    const kiosk = {
      mode_code: code,
      mode_label: label,
      temperature,
      sensor: c.sensor ? { code: 'veraltet', label: c.sensor } : null,
      setpoint: { temperature: '21.00' },
      would_heat: wouldHeat,
      window_open: c.open ?? false,
      ...window,
      emergency: null,
    } as unknown as KioskRoom;
    assert.equal(roomStatus(card).label, c.expected);
    assert.equal(kioskStatus(kiosk).label, c.expected);
  });
}

test('Raumkarte und Kiosk: eine Notfallstufe steht vor allem anderen, mit dem Wort des Servers', () => {
  const emergency = { stage_label: 'Fühler ohne Wert, Ersatz misst', headline: 'Kopf', detail: '' };
  const expected = { kind: 'emergency', label: emergency.stage_label, attention: true };
  assert.deepEqual(roomStatus({ emergency } as unknown as Room), expected);
  assert.deepEqual(kioskStatus({ emergency } as unknown as KioskRoom), expected);
});

test('Verbindungen: jeder Zustand des Servers hat ein deutsches Wort (Karte 4FD7E1C2)', () => {
  assert.deepEqual(
    ['running', 'configured', 'off', 'missing', 'starting', 'stopped', 'error'].map((s) => connectionState(s).text),
    ['Läuft', 'Eingerichtet', 'Ausgeschaltet', 'Nicht bereit', 'Startet', 'Gestoppt', 'Fehler'],
  );
  assert.deepEqual(connectionState('kaputt'), { text: 'kaputt', tone: 'warn' });
});

test('Fensterzeile der Raumseite und Statuswort nennen den Alarm gleich', () => {
  const sensor = (patch: object) => ({ window_open: true, window_open_by_temperature: false, window_alarm: true, ...patch }) as Room['sensor'];
  assert.equal(windowStatusLabel(sensor({})), 'vergessen');
  assert.equal(windowStatusLabel(sensor({ window_open_by_temperature: true })), 'vergessen · vermutlich offen (Temperaturverlauf)');
  assert.equal(windowStatusLabel(sensor({ window_alarm: false })), 'offen');
  assert.equal(windowStatusLabel(sensor({ window_alarm: false, window_open: false })), 'geschlossen');
  assert.equal(windowStatusLabel(sensor({ window_alarm: false, window_open: null })), 'unbekannt');
});
