import assert from 'node:assert/strict';
import { test } from 'node:test';
import { ApiError } from '../src/lib/api.ts';
import { deviceFailure, failureText } from '../src/lib/devices/errors.ts';
import { connectionStatus, drawnLines, modeLabel, nodeDeviceId, portIndex, portLabel, rejectionReason, undrawnConnections, valvesOfDevice } from '../src/lib/devices/map-logic.ts';
import { EMPTY_PREFS, STORAGE_KEY, loadPrefs, parsePrefs, savePrefs } from '../src/lib/devices/storage.ts';
import { map, sensor } from './devices-fixture.ts';

test('Ablehnung kommt aus den Tabellen des Servers, nichts wird errechnet', () => {
  const p = portIndex(map);
  assert.equal(rejectionReason(map, p.get('d1.hum')!, p.get('z7.source')!), 'Falsche Wertart.');
  assert.equal(rejectionReason(map, p.get('d1.temp')!, p.get('z7.source')!), null);
  assert.equal(rejectionReason(map, p.get('d1.temp')!, p.get('d1.battery')!), map.technical_reason);
  assert.equal(rejectionReason(map, p.get('d1.temp')!, p.get('d1.hum')!), map.same_side.out);
  assert.match(rejectionReason(map, p.get('d1.temp')!, p.get('d1.temp')!)!, /mit sich selbst/);
});

test('ein technischer Eingang mit eigener Sperre nennt seinen Grund statt des allgemeinen (Anzeigegerät)', () => {
  const p = portIndex(map);
  const comfort = { ...p.get('d1.temp')!, id: 'd3.comfort', node_id: 'device:3', direction: 'in' as const, technical: true, blocked_reason: 'Kein Anzeigewert: thermoctl schreibt in dieses Feld nichts.' };
  assert.equal(rejectionReason(map, p.get('d1.temp')!, comfort), comfort.blocked_reason);
  assert.equal(rejectionReason(map, comfort, p.get('d1.temp')!), comfort.blocked_reason);
  // Ohne eigene Sperre bleibt es beim allgemeinen Satz.
  assert.equal(rejectionReason(map, p.get('d1.battery')!, comfort), map.technical_reason);
});

test('ein Anzeige-Eingang heißt in Alltagssprache, der Rohname nur mit „technische Werte zeigen“', () => {
  const display = { ...portIndex(map).get('d1.temp')!, label: 'Anzeige: Temperatur', property_name: 'remote_temperature' };
  assert.equal(portLabel(display, false), 'Anzeige: Temperatur');
  assert.equal(portLabel(display, true), 'Anzeige: Temperatur (remote_temperature)');
  // Ein Feld, das schon so heißt, bekommt den Namen nicht doppelt.
  const raw = { ...display, label: 'comfort_temperature_min', property_name: 'comfort_temperature_min' };
  assert.equal(portLabel(raw, true), 'comfort_temperature_min');
});

test('gezeichnet werden nur Linien mit beiden sichtbaren Anschlüssen', () => {
  const p = portIndex(map);
  const all = new Set(p.keys());
  assert.equal(drawnLines(map, all, p).length, 1);
  assert.equal(drawnLines(map, new Set(['d1.temp']), p).length, 0);
  assert.deepEqual(undrawnConnections(map).map((c) => c.id), ['c2']);
});

test('eine Anzeigelinie trägt ihren Stand in Titel und Vorlesetext der Karte', () => {
  const p = portIndex(map);
  const status = { state: 'pending' as const, text: 'Gesendet: 21,4 °C, vom Gerät noch nicht bestätigt.' };
  const shown = { ...map, connections: [{ ...map.connections[0], slot: 'display', display_status: status }] };
  const [line] = drawnLines(shown, new Set(p.keys()), p);
  assert.equal(line.title, 'Fühler Wohnzimmer → Messquelle – Gesendet: 21,4 °C, vom Gerät noch nicht bestätigt.');
  // Linien ohne Anzeige bleiben, wie sie sind.
  assert.equal(drawnLines(map, new Set(p.keys()), p)[0].title, 'Fühler Wohnzimmer → Messquelle');
  assert.equal(connectionStatus(shown.connections[0]), status.text);
  assert.equal(connectionStatus(map.connections[0]), null);
});

test('Betriebsart und Ventile stammen aus den Serverdaten', () => {
  assert.equal(modeLabel(map, 'controlled'), 'Geregelt');
  assert.equal(modeLabel(map, 'unbekannt'), 'unbekannt');
  assert.equal(modeLabel(map, null), '');
  assert.equal(valvesOfDevice(map, 2).length, 1);
  assert.equal(valvesOfDevice(map, null).length, 0);
  assert.equal(nodeDeviceId(sensor), 1);
});

test('Fehlerabbildung: Konflikt, Sitzung, Netz, Berechtigung, Eingabe', () => {
  const conflict = deviceFailure(new ApiError('http', 409, 'Der Aktor gehört schon zu Zone X.', false, 'actuator_in_other_zone'));
  assert.equal(conflict.kind, 'conflict');
  assert.equal(conflict.isConflict, true);
  assert.equal(conflict.reload, true);
  assert.equal(conflict.code, 'actuator_in_other_zone');
  assert.equal(failureText(conflict), 'Der Aktor gehört schon zu Zone X.');
  const session = deviceFailure(new ApiError('unauthorized', 401, 'x'));
  assert.equal(session.kind, 'session');
  assert.equal(session.reload, false);
  const net = deviceFailure(new ApiError('network', 0, 'offline'));
  assert.equal(net.kind, 'network');
  assert.equal(net.reload, true);
  assert.match(failureText(net), /neu gelesen/);
  assert.equal(deviceFailure(new ApiError('forbidden', 403, '')).message, 'Dafür fehlt die Berechtigung.');
  const bad = deviceFailure(new ApiError('http', 422, 'Bitte eine Zahl angeben.', false, 'x', 'step_k'));
  assert.equal(bad.kind, 'validation');
  assert.equal(bad.field, 'step_k');
  assert.equal(bad.reload, false);
  assert.equal(deviceFailure(new Error('boom')).kind, 'server');
});

test('Speicher: kaputte, fehlende und gesperrte Werte ergeben leere Voreinstellung', () => {
  assert.deepEqual(parsePrefs(null), EMPTY_PREFS);
  assert.deepEqual(parsePrefs('{kaputt'), EMPTY_PREFS);
  const ok = parsePrefs(JSON.stringify({
    pos: { a: { x: 1, y: 2 }, b: { x: 'x', y: 1 }, c: null },
    view: { x: 1, y: 2, k: 0.5 }, collapsed: ['a', 3], technical: true,
  }));
  // Ältere Stände ohne Merkmal gelten mit Inhalt als noch nicht an den Server gesendet.
  assert.deepEqual(ok, { pos: { a: { x: 1, y: 2 } }, view: { x: 1, y: 2, k: 0.5 }, collapsed: ['a'], technical: true, dirty: true });
  assert.equal(parsePrefs(JSON.stringify({ technical: true })).dirty, false);
  assert.equal(parsePrefs(JSON.stringify({ pos: { a: { x: 1, y: 2 } }, dirty: false })).dirty, false);
  assert.equal(parsePrefs(JSON.stringify({ view: { x: 1, y: 2, k: 0 } })).view, null);
  const throwing = () => ({ getItem: () => { throw new Error('gesperrt'); }, setItem: () => { throw new Error('voll'); } });
  assert.deepEqual(loadPrefs(throwing), EMPTY_PREFS);
  assert.doesNotThrow(() => savePrefs(EMPTY_PREFS, throwing));
  assert.deepEqual(loadPrefs(() => null), EMPTY_PREFS);
  const mem: Record<string, string> = {};
  const store = () => ({ getItem: (k: string) => mem[k] ?? null, setItem: (k: string, v: string) => void (mem[k] = v) });
  savePrefs({ ...EMPTY_PREFS, technical: true }, store);
  assert.ok(mem[STORAGE_KEY]);
  assert.equal(loadPrefs(store).technical, true);
});

// -- Runde 3 (Karte 4214B981, B5/B6/B7): Optionstext der Liste ------------------------------

import { portOption } from '../src/lib/devices/map-logic.ts';
import { port } from './devices-fixture.ts';

test('die Option nennt das Gerät, damit es nach der Wahl sichtbar bleibt', () => {
  const p = port({ id: 'x', node_id: 'device:1', direction: 'out', label: 'Temperaturmessung' });
  assert.equal(portOption('Thermometer Flur', p, false, false), 'Thermometer Flur – Temperaturmessung (Ausgang)');
});

test('kein doppelter Doppelpunkt beim Anzeige-Eingang', () => {
  const p = port({ id: 'x', node_id: 'device:9', direction: 'in', label: 'Anzeige: Luftfeuchtigkeit' });
  const text = portOption('E-Ink Bad', p, false, false);
  assert.equal(text, 'E-Ink Bad – Anzeige: Luftfeuchtigkeit (Eingang)');
  assert.equal(text.split(':').length - 1, 1);
});

test('„passt nicht“ steht vorn, damit es bei 390 px nicht abgeschnitten wird', () => {
  const p = port({
    id: 'x', node_id: 'device:9', direction: 'in', label: 'comfort_temperature_min',
    property_name: 'comfort_temperature_min', technical: true,
  });
  assert.equal(portOption('E-Ink Bad', p, true, true), 'passt nicht · E-Ink Bad – comfort_temperature_min (Eingang, technisch)');
});

test('mit „technische Werte zeigen“ steht der Rohname hinter dem Alltagsnamen', () => {
  const p = port({ id: 'x', node_id: 'device:9', direction: 'in', label: 'Anzeige: Temperatur', property_name: 'remote_temperature' });
  assert.equal(portOption('E-Ink Bad', p, true, false), 'E-Ink Bad – Anzeige: Temperatur (remote_temperature) (Eingang)');
});

// -- Runde 4 (Karte 4214B981, B1): der eigene Anschluss in der zweiten Auswahl ---------------

import { unfitForSecond } from '../src/lib/devices/map-logic.ts';

test('der im ersten Anschluss gewählte Anschluss trägt in der zweiten Auswahl „passt nicht · “', () => {
  const p = portIndex(map);
  const first = p.get('d1.temp')!;
  assert.equal(unfitForSecond(map, first, first), true);
  assert.match(portOption('Thermometer Flur', first, false, unfitForSecond(map, first, first)), /^passt nicht · Thermometer Flur – /);
  // Passendes bleibt ohne Vorsatz, Unpassendes trägt ihn, ohne ersten Anschluss nichts.
  assert.equal(unfitForSecond(map, first, p.get('z7.source')!), false);
  assert.equal(unfitForSecond(map, p.get('d1.hum')!, p.get('z7.source')!), true);
  assert.equal(unfitForSecond(map, null, first), false);
});
