import assert from 'node:assert/strict';
import { test } from 'node:test';
import { readFileSync } from 'node:fs';
import { ApiError } from '../src/lib/api.ts';
import {
  DIAGRAM_MIN_SCALE, LQI_NOTE, canRefresh, initialScrollLeft, formatRemaining, linkStroke, nodesWeakestFirst, pageNotice, pollingDue, sourceText,
  qualityLabel, qualityOfLqi, refreshFailure, stateBadge, throttleRemainingS, waitHintVisible, WEAK_BELOW, GOOD_FROM,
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
  assert.equal(pollingDue('requested', false), true);
  assert.equal(pollingDue('requested', true), false, 'Server meldet: ohne Antwort, Nachladen endet');
  assert.equal(pollingDue('ok', false), false);
  assert.equal(pollingDue('none', false), false);
  assert.equal(pollingDue('error', false), false);
});

test('Abruf ohne Antwort (request_timed_out): nicht „Aktuell“, deutlicher Hinweis mit Stand, Knopf bedienbar', () => {
  const m = fixture('timeout');
  assert.equal(m.request_timed_out, true);
  assert.equal(m.state, 'ok');
  const b = stateBadge(m.state, m.request_timed_out);
  assert.notEqual(b.text, 'Aktuell');
  assert.equal(b.text, 'Veraltet – Abruf ohne Antwort');
  assert.equal(b.tone, 'error');
  const n = pageNotice(m, T('2026-12-02T05:03:00Z'))!;
  assert.equal(n.tone, 'warn');
  assert.match(n.text, /Zigbee2MQTT hat auf den Abruf nicht geantwortet\. Stand der Karte: vor 3 Minuten/);
  assert.equal(canRefresh(m, T(m.next_request_at!) + 1, null, false), true);
  assert.equal(canRefresh(m, T(m.next_request_at!) - 60_000, null, false), false, 'Drosselung gilt weiter');
  // Auch wenn der Server den Zustand noch auf „requested“ ließe, bleibt der Knopf nach Ablauf bedienbar.
  assert.equal(canRefresh({ ...m, state: 'requested' }, T(m.next_request_at!) + 1, null, false), true);
  // Ohne Zeitstempel der Karte.
  assert.match(pageNotice({ ...m, taken_at: null }, 0)!.text, /Es liegt noch keine Karte vor/);
});

test('Hinweis „Nächster Abruf in …“ und aria-describedby des Knopfes hängen an derselben Bedingung', () => {
  const ok = fixture('ok');
  const req = fixture('requested');
  assert.equal(waitHintVisible(ok, 120), true);
  assert.equal(waitHintVisible(ok, 0), false);
  assert.equal(waitHintVisible(req, 120), false, 'während „requested“ gibt es das Element nicht, also auch keine Referenz');
  assert.equal(waitHintVisible({ ...req, request_timed_out: true }, 120), true);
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
  assert.equal(stateBadge('none', true).text, 'Abruf ohne Antwort');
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
  assert.equal(LQI_NOTE, 'Zigbee2MQTT liefert für die Netzkarte LQI, aber keinen RSSI-Wert.');
});

test('Quelle der Karte: externes Zigbee2MQTT mit Hostname, sonst diese Anlage', () => {
  assert.equal(sourceText({ kind: 'external', host: 'z2m.example.invalid' }), 'Quelle: externes Zigbee2MQTT (z2m.example.invalid)');
  assert.equal(sourceText({ kind: 'local', host: null }), 'Quelle: Zigbee2MQTT dieser Anlage');
  assert.equal(sourceText(fixture('ok').source), 'Quelle: Zigbee2MQTT dieser Anlage');
});

test('Anfangsausschnitt (Runde 5): ohne schwache Knoten oder wenn sie mittig schon ganz zu sehen sind, steht der Koordinator in der Mitte', () => {
  // Bereich 300 px breit, Inhalt 600 px, Koordinator bei 300: mittig heißt scrollLeft 150.
  assert.equal(initialScrollLeft(300, 600, 300, []), 150);
  assert.equal(initialScrollLeft(300, 600, 300, [{ x0: 160, x1: 440 }]), 150);
});

test('Anfangsausschnitt (Runde 5): ein schwacher Knoten links außerhalb wird mit der kleinsten Verschiebung ganz gezeigt', () => {
  // Abnahmenetz „lange Namen“ auf 390 px: beide schwachen Knoten links vom Koordinator.
  const left = initialScrollLeft(300, 600, 300, [{ x0: 40, x1: 180 }, { x0: 30, x1: 290 }]);
  assert.equal(left, 30, 'linker Rand des linken Knotens');
  // rechts außerhalb: rechter Rand bündig
  assert.equal(initialScrollLeft(300, 600, 300, [{ x0: 420, x1: 520 }]), 220);
});

test('Anfangsausschnitt (Runde 5): passen nicht alle schwachen Knoten zusammen hinein, zählen die schwächsten zuerst', () => {
  // Der erste (schwächste) liegt rechts, der zweite links; zusammen breiter als der Bereich.
  const weak = [{ x0: 480, x1: 590 }, { x0: 10, x1: 120 }];
  assert.equal(initialScrollLeft(300, 600, 300, weak), 290);
  assert.equal(initialScrollLeft(300, 600, 300, [...weak].reverse()), 10);
  // Ein einzelner Knoten breiter als der Bereich wird übersprungen, der nächste zählt.
  assert.equal(initialScrollLeft(300, 600, 300, [{ x0: 0, x1: 400 }, { x0: 500, x1: 560 }]), 260);
});

test('Anfangsausschnitt (Runde 5): nie außerhalb des Inhalts, auch nicht ohne Überstand', () => {
  assert.equal(initialScrollLeft(300, 600, 20, []), 0);
  assert.equal(initialScrollLeft(300, 600, 590, []), 300);
  assert.equal(initialScrollLeft(300, 300, 150, [{ x0: 0, x1: 120 }]), 0);
  assert.equal(initialScrollLeft(300, 200, 100, []), 0);
});

test('Maßstab (Runde 5): die kleinste Schrift im Diagramm (13 Einheiten) bleibt bei mindestens 11 px', () => {
  assert.ok(13 * DIAGRAM_MIN_SCALE >= 11 - 1e-9);
  assert.ok(DIAGRAM_MIN_SCALE < 11 / 12, 'kleiner als zuvor: große Netze passen eher ohne Verschieben');
});
