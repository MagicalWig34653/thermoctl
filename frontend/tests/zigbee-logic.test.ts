import assert from 'node:assert/strict';
import { test } from 'node:test';
import { readFileSync } from 'node:fs';
import { ApiError } from '../src/lib/api.ts';
import {
  LQI_NOTE, canRefresh, formatRemaining, labelVisible, linkStroke, nodesWeakestFirst, pageNotice, pollingDue,
  qualityLabel, qualityOfLqi, refreshFailure, stateBadge, throttleRemainingS, WEAK_BELOW, GOOD_FROM,
} from '../src/lib/devices/zigbee.ts';
import type { ZigbeeMap } from '../src/lib/devices/zigbee-types.ts';

const fixture = (name: string): ZigbeeMap =>
  JSON.parse(readFileSync(new URL(`../src/lib/devices/fixtures/zigbee-map-${name}.json`, import.meta.url), 'utf8'));
const T = (iso: string) => new Date(iso).getTime();

test('Qualitätsklassen folgen den Schwellen des Vertrags (59/60, 129/130)', () => {
  assert.equal(WEAK_BELOW, 60);
  assert.equal(GOOD_FROM, 130);
  assert.equal(qualityOfLqi(0), 'weak');
  assert.equal(qualityOfLqi(59), 'weak');
  assert.equal(qualityOfLqi(60), 'fair');
  assert.equal(qualityOfLqi(129), 'fair');
  assert.equal(qualityOfLqi(130), 'good');
  assert.equal(qualityOfLqi(255), 'good');
  assert.equal(qualityOfLqi(null), 'weak');
});

test('Verbindungen sind nicht nur per Farbe unterscheidbar: Strichart und Dicke je Klasse verschieden', () => {
  const g = linkStroke('good');
  const f = linkStroke('fair');
  const w = linkStroke('weak');
  assert.equal(g.dash, '');
  assert.notEqual(f.dash, '');
  assert.notEqual(w.dash, '');
  assert.notEqual(f.dash, w.dash);
  assert.ok(w.width > f.width && f.width >= g.width - 1);
  assert.deepEqual(new Set([g.cssVar, f.cssVar, w.cssVar]).size, 3);
  assert.equal(qualityLabel('weak'), 'schwach');
  assert.equal(qualityLabel('fair'), 'mittel');
  assert.equal(qualityLabel('good'), 'gut');
});

test('Liste: schwächste zuerst, ohne Verbindung ganz vorn, bei Gleichstand nach Name', () => {
  const m = fixture('ok');
  const sorted = nodesWeakestFirst(m.nodes).map((n) => n.name);
  assert.equal(sorted[0], 'Gäste-WC Sensor');
  assert.equal(sorted[1], 'Bad Heizung');
  assert.equal(sorted.at(-1), 'Coordinator');
  assert.equal(sorted.length, m.nodes.length);
  const before = m.nodes.map((n) => n.name);
  nodesWeakestFirst(m.nodes);
  assert.deepEqual(m.nodes.map((n) => n.name), before, 'Eingabe bleibt unverändert');
});

test('Restzeit der Drosselung aus next_request_at, nie negativ, mit lokalem Retry-After', () => {
  const m = fixture('ok');
  const at = T(m.next_request_at!);
  assert.equal(throttleRemainingS(m, at - 192_400, null), 193);
  assert.equal(throttleRemainingS(m, at, null), 0);
  assert.equal(throttleRemainingS(m, at + 5000, null), 0);
  assert.equal(throttleRemainingS({ ...m, next_request_at: null }, at, null), 0);
  // Ein 429 mit Retry-After gilt, auch wenn die Karte nichts davon weiß.
  assert.equal(throttleRemainingS({ ...m, next_request_at: null }, at, at + 90_000), 90);
  assert.equal(throttleRemainingS(m, at - 10_000, at + 90_000), 100, 'der spätere der beiden Zeitpunkte gilt');
  assert.equal(formatRemaining(193), '3:13 min');
  assert.equal(formatRemaining(59), '0:59 min');
  assert.equal(formatRemaining(300), '5:00 min');
});

test('Knopf „Karte neu abrufen“: gesperrt bei Drosselung, laufender Anfrage, MQTT aus und ohne Recht', () => {
  const m = fixture('ok');
  const after = T(m.next_request_at!) + 1;
  assert.equal(canRefresh(m, after, null, false), true);
  assert.equal(canRefresh(m, after - 60_000, null, false), false, 'gedrosselt');
  assert.equal(canRefresh(m, after, null, true), false, 'Aufruf läuft');
  assert.equal(canRefresh(fixture('mqtt-off'), after, null, false), false, 'MQTT aus');
  assert.equal(canRefresh(fixture('none'), after, null, false), true, 'noch nie abgerufen');
});

test('Nachladen nur während „requested“ und höchstens drei Minuten', () => {
  const start = 1_000_000;
  assert.equal(pollingDue('requested', start, start + 5000), true);
  assert.equal(pollingDue('requested', start, start + 179_000), true);
  assert.equal(pollingDue('requested', start, start + 181_000), false);
  assert.equal(pollingDue('ok', start, start + 5000), false);
  assert.equal(pollingDue('none', start, start + 5000), false);
  assert.equal(pollingDue('error', start, start + 5000), false);
});

test('Fehler beim Abruf: 429 nennt die Restzeit, 503 den Grund, beides aus dem verschachtelten detail', () => {
  const throttled = new ApiError('http', 429, 'Too Many Requests', false, null, null, {
    detail: { code: 'zigbee_map_throttled', message: 'Zu früh.', retry_after_s: 123 },
  });
  const r = refreshFailure(throttled);
  assert.equal(r.kind, 'throttled');
  assert.equal(r.retryAfterS, 123);
  assert.match(r.message, /2:03 min/);
  const unavailable = new ApiError('http', 503, 'Service Unavailable', false, null, null, {
    detail: { code: 'zigbee_map_unavailable', message: 'MQTT ist nicht verbunden.' },
  });
  const u = refreshFailure(unavailable);
  assert.equal(u.kind, 'unavailable');
  assert.match(u.message, /MQTT ist nicht verbunden/);
  // Ohne lesbaren Körper trotzdem verständlich, nie „[object Object]“.
  assert.match(refreshFailure(new ApiError('http', 429, 'Too Many Requests')).message, /Zigbee|Karte|später/);
  assert.match(refreshFailure(new ApiError('http', 503, 'x')).message, /MQTT|Verbindung/);
  assert.equal(refreshFailure(new ApiError('forbidden', 403, 'nein')).kind, 'forbidden');
  assert.equal(refreshFailure(new ApiError('network', 0, 'weg')).kind, 'other');
});

test('Statusabzeichen und Hinweise für alle vier Zustände', () => {
  assert.equal(stateBadge('none').text, 'Keine Karte');
  assert.equal(stateBadge('requested').text, 'Wird abgerufen');
  assert.equal(stateBadge('ok').text, 'Aktuell');
  assert.equal(stateBadge('error').text, 'Fehler');
  assert.equal(stateBadge('ok').tone, 'ok');
  assert.equal(stateBadge('error').tone, 'error');
  assert.match(pageNotice(fixture('none'))!.text, /noch keine Netzkarte/i);
  assert.match(pageNotice(fixture('mqtt-off'))!.text, /MQTT/);
  assert.equal(pageNotice(fixture('mqtt-off'))!.tone, 'warn');
  assert.match(pageNotice(fixture('requested'))!.text, /Zigbee2MQTT/);
  const e = pageNotice(fixture('error'))!;
  assert.equal(e.tone, 'error');
  assert.match(e.text, /coordinator did not respond/);
  assert.match(e.text, /ältere Karte/);
  assert.equal(pageNotice(fixture('ok')), null);
  assert.equal(LQI_NOTE, 'Empfangsstärke als LQI (0–255). RSSI liefert Zigbee2MQTT in der Netzkarte nicht.');
});

test('Beschriftungen im Diagramm: Router und Schwache immer, Endgeräte nur in kleinen Netzen', () => {
  const m = fixture('ok');
  const n = (name: string) => m.nodes.find((x) => x.name === name)!;
  assert.equal(labelVisible(n('Coordinator'), 100), true);
  assert.equal(labelVisible(n('Flur Router'), 100), true);
  assert.equal(labelVisible(n('Bad Heizung'), 100), true, 'schwach');
  assert.equal(labelVisible(n('Küche Heizung'), 12), true);
  assert.equal(labelVisible(n('Küche Heizung'), 40), false);
});
