import assert from 'node:assert/strict';
import { test } from 'node:test';
import { ApiError } from '../src/lib/api.ts';
import { createApi } from '../src/lib/api.ts';
import { createOperationsClient } from '../src/lib/operations/client.ts';
import {
  countdownText, enableInstructions, fabricLabel, fabricTitle, formatPairingCode, matterActionError,
  canOpenAnotherWindow, createResponseOrder, expiryReloadDue, functionSummary, matterEntityGroups, matterStateLabel, switchedOn,
  qrModules, remainingSeconds, windowView,
} from '../src/lib/operations/matter.ts';
import { opsFailure } from '../src/lib/operations/logic.ts';
import type { MatterFunction, MatterFunctionZone } from '../src/lib/operations/types.ts';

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

const ROOMS = [{ id: 1, name: 'Bad' }, { id: 4, name: 'Büro' }];

test('Alte Bridge ohne Entitäten: je Zone ein Thermostat', () => {
  assert.deepEqual(matterEntityGroups({ zones: ROOMS, entities: null }), [
    { key: 'zone-1', title: 'Bad', items: [{ key: 'thermostat-0', label: 'Thermostat (Aus/Heizen)', name: null }] },
    { key: 'zone-4', title: 'Büro', items: [{ key: 'thermostat-0', label: 'Thermostat (Aus/Heizen)', name: null }] },
  ]);
  assert.deepEqual(matterEntityGroups({ zones: [] }), []);
});

test('Entitäten: nach Raum gruppiert in Zonenreihenfolge, Anlage zuletzt', () => {
  const groups = matterEntityGroups({
    zones: ROOMS,
    entities: [
      { zone_id: null, function: 'outdoor_temperature', name: 'Außentemperatur' },
      { zone_id: 4, function: 'thermostat', name: 'Büro' },
      { zone_id: 1, function: 'thermostat', name: 'Bad' },
      { zone_id: 1, function: 'window_contact', name: 'Bad Fenster' },
      { zone_id: 9, function: 'neu_aus_der_bridge', name: 'X' },
    ],
  });
  assert.deepEqual(groups.map((g) => g.title), ['Bad', 'Büro', 'Raum 9', 'Anlage']);
  assert.deepEqual(groups[0].items.map((i) => [i.label, i.name]), [
    ['Thermostat', null],
    ['Fensterkontakt', 'Bad Fenster'],
  ]);
  assert.deepEqual(groups[2].items.map((i) => i.label), ['neu_aus_der_bridge']);
  assert.deepEqual(groups[3].items.map((i) => [i.label, i.name]), [['Außentemperatur', null]]);
});

test('Eine leere Liste der Bridge bleibt leer, auch mit Zonen', () => {
  assert.deepEqual(matterEntityGroups({ zones: ROOMS, entities: [] }), []);
});

// -- Funktionen über Matter -------------------------------------------------------------------

const zone = (zone_id: number, over: Partial<MatterFunctionZone> = {}): MatterFunctionZone => ({
  zone_id, name: `Raum ${zone_id}`, enabled: true, override: null, available: true, reason: null, ...over,
});
const fn = (over: Partial<MatterFunction> = {}): MatterFunction => ({
  code: 'window_contact', label: 'Fensterkontakt', level: 'room', default: true, enabled: true, custom: false,
  available: true, reason: null, zones: [zone(1), zone(2)], ...over,
});

test('Zusammenfassung je Funktion: angepasste Räume und fehlende Verfügbarkeit', () => {
  assert.equal(functionSummary(fn()), null);
  assert.equal(functionSummary(fn({ zones: [zone(1, { override: false }), zone(2)] })), '1 Raum angepasst');
  assert.equal(
    functionSummary(fn({ zones: [zone(1, { override: false }), zone(2, { override: true })] })),
    '2 Räume angepasst',
  );
  assert.equal(
    functionSummary(fn({ available: false, zones: [zone(1, { available: false, reason: 'x' })] })),
    'Derzeit in keinem Raum verfügbar',
  );
  assert.equal(functionSummary(fn({ zones: [] })), null);
});

test('Schalterstellung: Nicht Verfügbares steht immer aus', () => {
  assert.equal(switchedOn({ enabled: true, available: true }), true);
  assert.equal(switchedOn({ enabled: false, available: true }), false);
  assert.equal(switchedOn({ enabled: true, available: false }), false);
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

// -- Kopplungsfenster ----------------------------------------------------------------------

const PAIRING = { qr_payload: 'MT:Y.K9042C00KA0648G00', manual_code: '3497-011-2332' };
const NOW = at('2026-11-30T10:00:00.000Z');

test('Fenster: ungekoppelt zeigt QR und Code ohne Ablauf', () => {
  const view = windowView({ window: { open: true, kind: 'initial', expires_at: null }, pairing: PAIRING }, NOW);
  assert.deepEqual(view, { kind: 'pairing', additional: false, qrPayload: PAIRING.qr_payload, manualCode: PAIRING.manual_code, expiresAt: null });
});

test('Fenster: zusätzliches Fenster mit Code und Ablauf', () => {
  const view = windowView({ window: { open: true, kind: 'additional', expires_at: EXPIRES }, pairing: PAIRING }, NOW);
  assert.equal(view.kind, 'pairing');
  assert.equal(view.kind === 'pairing' && view.additional, true);
  assert.equal(view.kind === 'pairing' && view.expiresAt, EXPIRES);
});

test('Fenster abgelaufen: QR und Code verschwinden sofort, egal was die Abfrage liefert', () => {
  const status = { window: { open: true, kind: 'additional' as const, expires_at: EXPIRES }, pairing: PAIRING };
  assert.deepEqual(windowView(status, at('2026-11-30T10:15:00.000Z')), { kind: 'expired' });
  assert.deepEqual(windowView(status, at('2026-11-30T11:00:00.000Z')), { kind: 'expired' });
});

test('Fenster offen ohne Code: von einem anderen System geöffnet, mit Ablauf falls bekannt', () => {
  assert.deepEqual(
    windowView({ window: { open: true, kind: 'additional', expires_at: EXPIRES }, pairing: null }, NOW),
    { kind: 'foreign', expiresAt: EXPIRES },
  );
  assert.deepEqual(
    windowView({ window: { open: true, kind: 'additional', expires_at: null }, pairing: null }, NOW),
    { kind: 'foreign', expiresAt: null },
  );
  assert.deepEqual(
    windowView({ window: { open: true, kind: 'additional', expires_at: EXPIRES }, pairing: null }, at('2026-11-30T10:20:00.000Z')),
    { kind: 'expired' },
  );
});

test('Fenster geschlossen oder Bridge stumm: nichts anzeigen', () => {
  assert.deepEqual(windowView({ window: { open: false, kind: null, expires_at: null }, pairing: null }, NOW), { kind: 'none' });
  assert.deepEqual(windowView({ window: null, pairing: null }, NOW), { kind: 'none' });
});

test('„Weiteres System koppeln“ nur gekoppelt, Bridge antwortet und kein Fenster offen', () => {
  const apple = [{ index: 1, label: '', vendor_id: 4937, vendor_name: 'Apple' }];
  assert.equal(canOpenAnotherWindow({ state: 'running', fabrics: apple }, { kind: 'none' }), true);
  assert.equal(canOpenAnotherWindow({ state: 'running', fabrics: apple }, { kind: 'foreign', expiresAt: null }), false);
  assert.equal(canOpenAnotherWindow({ state: 'running', fabrics: apple }, { kind: 'expired' }), false);
  assert.equal(canOpenAnotherWindow({ state: 'running', fabrics: [] }, { kind: 'none' }), false);
  assert.equal(canOpenAnotherWindow({ state: 'stopped', fabrics: apple }, { kind: 'none' }), false);
});

test('Nach dem Ablauf sofort neu lesen, bei Fehlschlag alle fünf Sekunden erneut', () => {
  const expired = { kind: 'expired' } as const;
  assert.equal(expiryReloadDue(expired, null, NOW), true);
  assert.equal(expiryReloadDue(expired, NOW, NOW + 4999), false);
  assert.equal(expiryReloadDue(expired, NOW, NOW + 5000), true);
  assert.equal(expiryReloadDue({ kind: 'none' }, null, NOW), false);
});

// -- Reihenfolge der Antworten --------------------------------------------------------------

test('Nur die jüngste Leseantwort gilt', () => {
  const order = createResponseOrder();
  const first = order.startRead();
  const second = order.startRead();
  assert.equal(order.acceptRead(first), false);
  assert.equal(order.acceptRead(second), true);
});

test('Eine Aktionsantwort ersetzt alle älteren, auch eine verspätete Leseantwort', () => {
  const order = createResponseOrder();
  const read = order.startRead(); // „Status neu laden“
  order.acceptAction(); // „Fenster schließen“ kommt zuerst zurück
  assert.equal(order.acceptRead(read), false);
  assert.equal(order.acceptRead(order.startRead()), true);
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
  await client.matterFunctions();
  await client.setMatterFunction('boost', null, true);
  await client.setMatterFunction('boost', 3, null);
  assert.deepEqual(
    calls.map((c) => [c.method, c.url, c.body]),
    [
      ['GET', '/p/ui-api/matter', undefined],
      ['POST', '/p/ui-api/matter/window', { open: true }],
      ['POST', '/p/ui-api/matter/window', { open: false }],
      ['POST', '/p/ui-api/matter/fabrics/3/remove', { confirm: true }],
      ['POST', '/p/ui-api/matter/reset-pairing', { confirm: true }],
      ['GET', '/p/ui-api/matter/functions', undefined],
      ['PUT', '/p/ui-api/matter/functions', { function: 'boost', zone_id: null, enabled: true }],
      ['PUT', '/p/ui-api/matter/functions', { function: 'boost', zone_id: 3, enabled: null }],
    ],
  );
});
