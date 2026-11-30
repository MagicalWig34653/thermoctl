import assert from 'node:assert/strict';
import { test } from 'node:test';
import { ApiError } from '../src/lib/api.ts';
import { createApi } from '../src/lib/api.ts';
import { createOperationsClient } from '../src/lib/operations/client.ts';
import {
  countdownText, enableInstructions, fabricLabel, fabricTitle, formatPairingCode, matterActionError,
  matterEntities, matterEntityKind, matterStateLabel, qrModules, remainingSeconds,
} from '../src/lib/operations/matter.ts';
import { opsFailure } from '../src/lib/operations/logic.ts';

// -- Status ---------------------------------------------------------------------------------

test('Statusbeschriftung: jeder Zustand des Vertrags hat einen deutschen Text und einen Ton', () => {
  assert.deepEqual(matterStateLabel('running'), { text: 'Läuft', tone: 'ok' });
  assert.deepEqual(matterStateLabel('starting'), { text: 'Startet', tone: 'neutral' });
  assert.deepEqual(matterStateLabel('stopped'), { text: 'Gestoppt', tone: 'warn' });
  assert.deepEqual(matterStateLabel('error'), { text: 'Fehler', tone: 'error' });
  assert.deepEqual(matterStateLabel('off'), { text: 'Ausgeschaltet', tone: 'neutral' });
});

test('Unbekannter Zustand wird nicht verschluckt, sondern roh gezeigt', () => {
  assert.deepEqual(matterStateLabel('kaputt' as never), { text: 'kaputt', tone: 'warn' });
});

// -- Gekoppelte Systeme ---------------------------------------------------------------------

test('Herstellername, sonst „Unbekanntes System“ -- auch bei leerem Namen', () => {
  assert.equal(fabricTitle({ index: 1, label: '', vendor_id: 4937, vendor_name: 'Apple' }), 'Apple');
  assert.equal(fabricTitle({ index: 2, label: '', vendor_id: 65521, vendor_name: null }), 'Unbekanntes System');
  assert.equal(fabricTitle({ index: 3, label: '', vendor_id: null, vendor_name: '  ' }), 'Unbekanntes System');
});

test('Label nur, wenn der Controller eins gesetzt hat; Leerraum zählt nicht', () => {
  assert.equal(fabricLabel({ index: 1, label: 'Zuhause', vendor_id: 4937, vendor_name: 'Apple' }), 'Zuhause');
  assert.equal(fabricLabel({ index: 1, label: '   ', vendor_id: 4937, vendor_name: 'Apple' }), null);
  assert.equal(fabricLabel({ index: 1, label: '', vendor_id: 4937, vendor_name: 'Apple' }), null);
});

// -- In Apple Home verfügbar ------------------------------------------------------------------

test('Entitäten: ohne Angabe der API je Zone ein Thermostat', () => {
  assert.deepEqual(matterEntities({ zones: [{ id: 1, name: 'Bad' }, { id: 4, name: 'Büro' }] }), [
    { zone_id: 1, kind: 'thermostat', name: 'Bad' },
    { zone_id: 4, kind: 'thermostat', name: 'Büro' },
  ]);
  assert.deepEqual(matterEntities({ zones: [] }), []);
});

test('Entitäten: liefert die API eine Liste, gilt nur diese', () => {
  const entities = [
    { zone_id: null, kind: 'outdoor_sensor', name: 'Außentemperatur' },
    { zone_id: 1, kind: 'thermostat', name: 'Bad' },
  ];
  assert.deepEqual(matterEntities({ zones: [{ id: 1, name: 'Bad' }, { id: 2, name: 'Flur' }], entities }), entities);
  assert.deepEqual(matterEntities({ zones: [{ id: 1, name: 'Bad' }], entities: [] }), []);
});

test('Art-Beschriftung aus der Tabelle, Unbekanntes roh', () => {
  assert.equal(matterEntityKind('thermostat'), 'Thermostat (Aus/Heizen)');
  assert.equal(matterEntityKind('outdoor_sensor'), 'outdoor_sensor');
});

// -- Code -----------------------------------------------------------------------------------

test('Manueller Code: 11 Ziffern in Gruppen 4-3-4, schon formatierte bleiben gleich', () => {
  assert.equal(formatPairingCode('34970112332'), '3497-011-2332');
  assert.equal(formatPairingCode('3497-011-2332'), '3497-011-2332');
  assert.equal(formatPairingCode(' 3497 011 2332 '), '3497-011-2332');
});

test('Langer Code (21 Ziffern) in 4-3-4-5-5, Unbekanntes unverändert', () => {
  assert.equal(formatPairingCode('749701123365521327694'), '7497-011-2336-55213-27694');
  assert.equal(formatPairingCode('MT:ABC'), 'MT:ABC');
});

// -- Countdown ------------------------------------------------------------------------------

const EXPIRES = '2026-11-30T10:15:00.000Z';
const at = (iso: string) => new Date(iso).getTime();

test('Restzeit in ganzen Sekunden, aufgerundet, nie negativ', () => {
  assert.equal(remainingSeconds(EXPIRES, at('2026-11-30T10:00:00.000Z')), 900);
  assert.equal(remainingSeconds(EXPIRES, at('2026-11-30T10:14:59.200Z')), 1);
  assert.equal(remainingSeconds(EXPIRES, at('2026-11-30T10:16:00.000Z')), 0);
  assert.equal(remainingSeconds(null, at('2026-11-30T10:00:00.000Z')), null);
  assert.equal(remainingSeconds('kein Datum', 0), null);
});

test('Countdown-Text mm:ss, danach „abgelaufen“', () => {
  assert.equal(countdownText(EXPIRES, at('2026-11-30T10:00:00.000Z')), 'noch 15:00 min');
  assert.equal(countdownText(EXPIRES, at('2026-11-30T10:10:55.000Z')), 'noch 4:05 min');
  assert.equal(countdownText(EXPIRES, at('2026-11-30T10:15:00.000Z')), 'abgelaufen');
  assert.equal(countdownText(null, 0), null);
});

// -- QR -------------------------------------------------------------------------------------

test('QR: quadratisch mit Ruhezone von vier Modulen, Pfad nur aus dunklen Modulen', () => {
  const qr = qrModules('MT:Y.K9042C00KA0648G00');
  const inner = qr.size - 2 * 4;
  assert.ok(inner >= 21 && (inner - 21) % 4 === 0, `gültige QR-Größe, war ${inner}`);
  assert.ok(qr.path.startsWith('M4 4h1v1h-1z'), qr.path.slice(0, 20)); // Ecke des Suchmusters
  assert.ok(!/M[0-3] /.test(qr.path), 'keine dunklen Module in der Ruhezone links');
  assert.ok(!/M\d+ [0-3]h/.test(qr.path), 'keine dunklen Module in der Ruhezone oben');
});

test('QR: anderer Inhalt ergibt ein anderes Bild', () => {
  assert.notEqual(qrModules('MT:AAAA').path, qrModules('MT:BBBB').path);
});

// -- Einschalten ----------------------------------------------------------------------------

test('Einschalten: Add-on über die Option matter_bridge, Container über die Umgebung', () => {
  const addon = enableInstructions(true);
  assert.match(addon, /matter_bridge/);
  assert.match(addon, /neu starten/i);
  assert.doesNotMatch(addon, /THERMOCTL_MATTER_BRIDGE/);
  const container = enableInstructions(false);
  assert.match(container, /THERMOCTL_MATTER_BRIDGE=on/);
});

// -- Fehler der Aktionen --------------------------------------------------------------------

const failureOf = (status: number, code: string, detail = 'x') => opsFailure(new ApiError('http', status, detail, false, code));

test('Fehlercodes des Vertrags werden zu verständlichen Sätzen', () => {
  assert.match(matterActionError(failureOf(409, 'bridge_unreachable')), /nicht erreichbar/);
  assert.match(matterActionError(failureOf(404, 'unknown_fabric')), /gibt es nicht mehr/);
  assert.match(matterActionError(failureOf(502, 'reset_failed')), /zurücksetzen/);
});

test('Unbekannter Code: Servertext bleibt sichtbar', () => {
  assert.equal(matterActionError(failureOf(502, 'something_else', 'Bridge meldet Unsinn.')), 'Bridge meldet Unsinn.');
});

// -- Client ---------------------------------------------------------------------------------

function harness() {
  const calls: { url: string; method: string; body: unknown }[] = [];
  const fetchFn = (async (url: string, init: RequestInit) => {
    calls.push({ url, method: init.method ?? 'GET', body: init.body === undefined ? undefined : JSON.parse(String(init.body)) });
    return new Response('{}', { status: 200, headers: { 'content-type': 'application/json' } });
  }) as unknown as typeof fetch;
  const api = createApi({ fetch: fetchFn, prefix: '/p', cookies: () => 'thermoctl_csrf=tok' });
  return { client: createOperationsClient(api), calls };
}

test('Matter-Aufrufe treffen die Endpunkte des Vertrags, schreibende mit Bestätigung', async () => {
  const { client, calls } = harness();
  await client.matter();
  await client.matterWindow(true);
  await client.matterWindow(false);
  await client.removeMatterFabric(3);
  await client.resetMatterPairing();
  assert.deepEqual(
    calls.map((c) => [c.method, c.url, c.body]),
    [
      ['GET', '/p/ui-api/matter', undefined],
      ['POST', '/p/ui-api/matter/window', { open: true }],
      ['POST', '/p/ui-api/matter/window', { open: false }],
      ['POST', '/p/ui-api/matter/fabrics/3/remove', { confirm: true }],
      ['POST', '/p/ui-api/matter/reset-pairing', { confirm: true }],
    ],
  );
});
