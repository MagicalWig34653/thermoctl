import assert from 'node:assert/strict';
import { test } from 'node:test';
import { readFileSync } from 'node:fs';
import { ApiError } from '../src/lib/api.ts';
import {
  DIAGRAM_MIN_SCALE, EMPTY_MAP_TEXT, LATE_POLL_INTERVAL_MS, LQI_NOTE, POLL_INTERVAL_MS, SCROLL_SLIDE_MS, USER_INPUT_WINDOW_MS, canRefresh, diagramLabel, initialAlignment, userScrollDetector, initialScrollLeft, formatRemaining, linkStroke, nodesWeakestFirst, pageNotice, pollIntervalMs, sourceText,
  qualityLabel, qualityOfLqi, refreshFailure, roomsLabel, stateBadge, throttleRemainingS, waitHintVisible, WEAK_BELOW, GOOD_FROM,
} from '../src/lib/devices/zigbee.ts';
import type { PageNotice } from '../src/lib/devices/zigbee.ts';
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

test('Nachladen: während der Abruf läuft alle 5 s, nach Ablauf langsamer weiter (Review PR #24)', () => {
  assert.equal(pollIntervalMs('requested', false), POLL_INTERVAL_MS);
  assert.equal(POLL_INTERVAL_MS, 5000);
  // Nach 180 s ohne Antwort nimmt der Server eine späte Karte weiter an (`ZigbeeMapState.accept`), und
  // `request_timed_out` endet damit. Die Seite lädt deshalb weiter nach, nur seltener, damit die späte
  // Karte von selbst erscheint, wie der Hinweis sagt; ohne Ende, solange der Zustand anhält, also auch
  // über die Drosselung (300 s) hinaus. Der Server meldet `state` dann je nach älterer Karte unterschiedlich.
  for (const state of ['requested', 'ok', 'none'] as const) {
    assert.equal(pollIntervalMs(state, true), LATE_POLL_INTERVAL_MS, state);
  }
  assert.ok(LATE_POLL_INTERVAL_MS > POLL_INTERVAL_MS && LATE_POLL_INTERVAL_MS <= 15_000);
  // Ohne laufenden oder ausgebliebenen Abruf wird nicht nachgeladen.
  for (const state of ['ok', 'none', 'error'] as const) assert.equal(pollIntervalMs(state, false), null, state);
  // Die Fixture der Zeitüberschreitung lädt nach, die einer fertigen Karte nicht.
  const t = fixture('timeout');
  assert.equal(pollIntervalMs(t.state, t.request_timed_out), LATE_POLL_INTERVAL_MS);
  const ok = fixture('ok');
  assert.equal(pollIntervalMs(ok.state, ok.request_timed_out), null);
});

test('Abruf ohne Ergebnis (request_timed_out): nicht „Aktuell“, deutlicher Hinweis, Knopf bedienbar', () => {
  const m = fixture('timeout');
  assert.equal(m.request_timed_out, true);
  assert.equal(m.state, 'ok');
  const b = stateBadge(m.state, m.request_timed_out);
  assert.notEqual(b.text, 'Aktuell');
  // Wie „Fehler“ mit älterer Karte: kein Zusatz „Veraltet“, die ältere Karte nennt der Hinweis (Runde 8).
  assert.equal(b.text, 'Abruf ohne Ergebnis');
  assert.equal(b.tone, 'error');
  const n = pageNotice(m, T('2026-12-02T05:03:00Z'))!;
  assert.equal(n.tone, 'error');
  assert.match(n.text, /^Kein Ergebnis nach drei Minuten\./);
  // Wie bei „Fehler“: nur „Angezeigt wird die ältere Karte.“; den Stand nennt die Zeile „Stand: …“ darüber.
  assert.match(n.text, /Angezeigt wird die ältere Karte\.$/);
  assert.doesNotMatch(n.text, /Stand|vor 3 Minuten/);
  assert.equal(canRefresh(m, T(m.next_request_at!) + 1, null, false), true);
  assert.equal(canRefresh(m, T(m.next_request_at!) - 60_000, null, false), false, 'Drosselung gilt weiter');
  // Auch wenn der Server den Zustand noch auf „requested“ ließe, bleibt der Knopf nach Ablauf bedienbar.
  assert.equal(canRefresh({ ...m, state: 'requested' }, T(m.next_request_at!) + 1, null, false), true);
  // Ohne Zeitstempel der Karte.
  assert.match(pageNotice({ ...m, taken_at: null }, 0)!.text, /Es liegt noch keine Karte vor/);
});

test('Abruf ohne Ergebnis (Abnahme Runde 8): kurz, die Handlung zuerst, Weg und Karte bleiben', () => {
  const m = fixture('timeout');
  const now = T('2026-12-02T05:15:00Z');
  // Sicher ist nur: nach 180 s kein verwertbares Ergebnis. Der Hinweis behauptet keine Ursache,
  // sondern sagt, was zu prüfen ist, und wo.
  const HEAD = 'Kein Ergebnis nach drei Minuten.';
  const DO = 'Prüfen, ob Zigbee2MQTT läuft und denselben Broker und dasselbe Basis-Topic nutzt wie thermoctl (';
  // Kommt die Karte doch noch, nimmt der Server sie an und die Seite lädt sie von selbst (pollIntervalMs).
  const AGAIN = 'dann erneut abrufen. Kommt die Karte später, erscheint sie hier von selbst.';
  const OLDER = 'Angezeigt wird die ältere Karte.';
  // Mit Recht auf „Verbindungen“: der Weg als Link in der Klammer.
  const admin = pageNotice(m, now, { connections: true })!;
  assert.equal(admin.text, `${HEAD} ${DO}`);
  assert.deepEqual(admin.link, {
    label: 'System & Betrieb › Verbindungen', to: '/system/verbindungen', after: `, Abschnitt „Zigbee2MQTT“), ${AGAIN} ${OLDER}`,
  });
  const shown = (n: PageNotice) => n.text + (n.link ? n.link.label + n.link.after : '');
  // Ohne Recht: derselbe Weg in Worten, kein Link, und wer die Seite öffnen kann.
  const reader = pageNotice(m, now, { connections: false })!;
  assert.equal(reader.link ?? null, null);
  assert.equal(
    reader.text,
    `${HEAD} ${DO}System & Betrieb › Verbindungen, Abschnitt „Zigbee2MQTT“; öffnet nur, wer die Anlage verwaltet), ${AGAIN} ${OLDER}`,
  );
  // Ohne ältere Karte (noch nie eine erhalten).
  const none = pageNotice({ ...m, state: 'none', taken_at: null, nodes: [], links: [] }, now, { connections: true })!;
  assert.equal(shown(none), `${HEAD} ${DO}System & Betrieb › Verbindungen, Abschnitt „Zigbee2MQTT“), ${AGAIN} Es liegt noch keine Karte vor.`);
  // Ältere Karte ohne Geräte: wie bei „Fehler“ kein Satz zur Karte (zu sehen ist keine, den Stand
  // nennt die Zeile darüber).
  const empty = pageNotice({ ...m, nodes: [], links: [] }, now, { connections: true })!;
  assert.match(shown(empty), /erscheint sie hier von selbst\.$/);
  // Externe Quelle: der Abschnitt heißt dort „Zigbee2MQTT (extern)“.
  const external = { ...m, source: { kind: 'external' as const, host: 'z2m.example.invalid' } };
  const ext = pageNotice(external, now, { connections: true })!;
  assert.match(ext.link!.after, /^, Abschnitt „Zigbee2MQTT \(extern\)“\), /);
  const extReader = pageNotice(external, now)!;
  assert.match(extReader.text, /Abschnitt „Zigbee2MQTT \(extern\)“; öffnet nur, wer die Anlage verwaltet\)/);
  // Handlung vor dem Zustand der Karte, keine Ursache behauptet. Dass die Karte nur später kommt (etwa
  // bei einem großen Netz), deckt der Satz zur späten Karte ab, ohne es als Grund hinzustellen.
  const all = [admin, reader, none, empty, ext, extReader].map(shown);
  for (const t of all) {
    const map = t.search(/Angezeigt wird|Es liegt noch/);
    assert.ok(map === -1 || t.indexOf('Prüfen, ob') < map, t);
    assert.doesNotMatch(t, /Stand/, 'den Stand nennt die Zeile „Stand: …“ über dem Hinweis');
    assert.doesNotMatch(t, /\bweil\b|\bliegt daran\b|\bist ausgefallen\b/);
    assert.match(t, /Kommt die Karte später, erscheint sie hier von selbst\./);
  }
  // Kurz: mit Recht höchstens 305 Zeichen, ohne Recht kommt „öffnet nur, wer die Anlage verwaltet“
  // dazu, höchstens 345 (längster Fall jeweils: externe Quelle mit älterer Karte, 305 bzw. 343 Zeichen;
  // der Satz zur späten Karte kostet 54). Vorher 509 bis 592.
  for (const t of [admin, none, empty, ext].map(shown)) assert.ok(t.length <= 305, `${t.length}: ${t}`);
  for (const t of [reader, extReader].map(shown)) assert.ok(t.length <= 345, `${t.length}: ${t}`);
});

test('Signalfarbe (Abnahme Runde 8): Abzeichen und Hinweis haben in jedem Fehlerzustand denselben Ton', () => {
  const now = T('2026-12-02T05:15:00Z');
  const timeout = fixture('timeout');
  const error = fixture('error');
  const states: [string, ZigbeeMap][] = [
    ...(['ok', 'none', 'requested', 'mqtt-off'] as const).map((n) => [n, fixture(n)] as [string, ZigbeeMap]),
    ['Fehler mit älterer Karte', error],
    ['Fehler ohne Karte', { ...error, taken_at: null, nodes: [], links: [] }],
    ['Fehler von thermoctl', { ...error, error_source: 'thermoctl', error_code: 'response_too_large' }],
    ['Zeitüberschreitung mit älterer Karte', timeout],
    ['Zeitüberschreitung ohne Karte', { ...timeout, state: 'none', taken_at: null, nodes: [], links: [] }],
    ['Zeitüberschreitung, ältere Karte leer', { ...timeout, nodes: [], links: [] }],
    ['Zeitüberschreitung, externe Quelle', { ...timeout, source: { kind: 'external', host: 'z2m.example.invalid' } }],
  ];
  let errorStates = 0;
  for (const [name, m] of states) {
    for (const connections of [true, false]) {
      const badge = stateBadge(m.state, m.request_timed_out);
      const notice = pageNotice(m, now, { connections });
      const red = badge.tone === 'error';
      assert.equal(notice?.tone === 'error', red, `${name} (Recht auf Verbindungen: ${connections}): Abzeichen ${badge.tone}, Hinweis ${notice?.tone}`);
      if (red) errorStates += 1;
    }
  }
  assert.equal(errorStates, 14, 'alle Fehler- und Zeitüberschreitungsfälle geprüft');
  // Mit älterer Karte heißt das Abzeichen wie ohne, so wie bei „Fehler“.
  assert.equal(stateBadge('ok', true).text, stateBadge('none', true).text);
  assert.equal(stateBadge('error').text, 'Fehler');
});

// Fest im Server: so lange wartet thermoctl auf die Karte, dann gilt der Abruf als ohne Ergebnis.
const REQUEST_WINDOW_S = Number(
  /^REQUEST_WINDOW_S = (\d+)$/m.exec(
    readFileSync(new URL('../../thermoctl/domain/zigbee_map.py', import.meta.url), 'utf8'),
  )![1],
);
const NUMBER_WORDS: Record<string, number> = { ein: 1, eine: 1, einer: 1, zwei: 2, drei: 3, vier: 4, fünf: 5, zehn: 10 };
/** Alle Zeitangaben eines Textes in Sekunden; eine unbestimmte („einige“, „ein paar“, „wenige“) ergibt NaN. */
function durations(text: string): number[] {
  const found: number[] = [];
  for (const m of text.matchAll(/(\d+|[a-zäöü]+(?: paar)?)\s+(Sekunden?|Minuten?|Stunden?)\b/gi)) {
    const word = m[1].toLowerCase();
    const n = /^\d+$/.test(word) ? Number(word) : (NUMBER_WORDS[word] ?? Number.NaN);
    const unit = m[2].toLowerCase().startsWith('sekunde') ? 1 : m[2].toLowerCase().startsWith('minute') ? 60 : 3600;
    found.push(n * unit);
  }
  return found;
}

test('Zeitangaben (Abnahme Runde 8): kein Hinweis verspricht weniger als die Wartezeit des Servers', () => {
  assert.equal(REQUEST_WINDOW_S, 180);
  const now = T('2026-12-02T05:15:00Z');
  const timeout = fixture('timeout');
  const texts: [string, string][] = [
    ['keine Karte', pageNotice(fixture('none'), now)!.text],
    ['Abruf läuft', pageNotice(fixture('requested'), now)!.text],
    ['Zeitüberschreitung ohne Karte', pageNotice({ ...timeout, state: 'none', taken_at: null, nodes: [], links: [] }, now)!.text],
    ['Zeitüberschreitung mit Recht', pageNotice({ ...timeout, taken_at: null }, now, { connections: true })!.text],
  ];
  // Die 180 s sind die Wartezeit von thermoctl, keine Zusage, wie lange das Netz braucht (Review PR #24).
  for (const [name, text] of texts.slice(0, 2)) {
    assert.match(text, /thermoctl wartet bis zu drei Minuten/, name);
    assert.doesNotMatch(text, /je nach Netz|dauer/, name);
  }
  for (const [name, text] of texts) {
    const ds = durations(text);
    assert.ok(ds.length > 0, `${name}: nennt eine Zeit („${text}“)`);
    for (const d of ds) {
      assert.ok(!Number.isNaN(d), `${name}: unbestimmte Zeitangabe („${text}“)`);
      assert.ok(d >= REQUEST_WINDOW_S, `${name}: ${d} s ist weniger als ${REQUEST_WINDOW_S} s („${text}“)`);
    }
  }
  // Der Prüfer selbst: erkennt die alten Angaben als zu kurz bzw. unbestimmt.
  assert.deepEqual(durations('das dauert je nach Netz etwa eine Minute'), [60]);
  assert.ok(Number.isNaN(durations('Das kann einige Minuten dauern')[0]));
  assert.deepEqual(durations('bis zu drei Minuten'), [180]);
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
  assert.equal(stateBadge('none', true).text, 'Abruf ohne Ergebnis');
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
  assert.match(e.text, /ältere Karte/);
  assert.equal(pageNotice(fixture('ok')), null);
  assert.equal(LQI_NOTE, 'Zigbee2MQTT liefert für die Netzkarte LQI, aber keinen RSSI-Wert.');
});

test('Fehler von Zigbee2MQTT: deutscher Satz, Ursache nur bei eindeutigem Rohtext, der Rohtext nur als Detail', () => {
  const base: ZigbeeMap = { ...fixture('error'), error_source: 'zigbee2mqtt' };
  const WAY = /In ein paar Minuten erneut abrufen\. Bleibt der Fehler, das Protokoll von Zigbee2MQTT prüfen\./;
  const head = 'Zigbee2MQTT konnte die Netzkarte nicht erstellen';
  // Zeitüberschreitung: immer der neutrale Satz, auch wenn der Rohtext den Koordinator nennt (Fixture,
  // mit älterer Karte). Wer nicht geantwortet hat, steht nur im Rohtext; die Seite rät es nicht.
  const neutral = `${head}: Bei der Abfrage kam eine Antwort nicht rechtzeitig. In ein paar Minuten erneut abrufen. `
    + 'Bleibt der Fehler, das Protokoll von Zigbee2MQTT prüfen.';
  const late = pageNotice(base)!;
  assert.equal(late.text, `${neutral} Angezeigt wird die ältere Karte.`);
  assert.doesNotMatch(late.text, /coordinator|failed|request|Meist|Koordinator/i, 'kein Rohtext, keine geratene Ursache');
  assert.equal(late.detail, 'Meldung von Zigbee2MQTT: Network map request failed: coordinator did not respond');
  for (const raw of [
    'Timeout - 0x1234 after 10000ms', 'Failed to execute networkmap: Timeout', 'networkmap timed out',
    'Coordinator timed out', 'timeout (10000ms)', 'Failed to execute networkmap: Timeout.',
    // Wartezeit von zigbee-herdsman (z-stack, znp.ts): „<Typ> - <Subsystem> - <Befehl> after <n>ms“.
    'SRSP - ZDO - mgmtLqiReq after 6000ms', 'AREQ - ZDO - mgmtLqiRsp after 10000ms',
    // Kreuzreview: „Coordinator“ steht im Text, nicht geantwortet hat aber ein Router.
    'Coordinator scan: Router 0x1234 did not respond',
  ]) {
    const n = pageNotice({ ...base, nodes: [], error: raw })!;
    assert.equal(n.text, neutral, raw);
    assert.equal(n.detail, `Meldung von Zigbee2MQTT: ${raw}`, raw);
  }
  // Der Koordinator ist beschäftigt, ohne ältere Karte: kein Hinweis auf eine ältere Karte.
  for (const raw of ['Failed to execute networkmap: Coordinator busy', 'Coordinator is busy']) {
    const busy = pageNotice({ ...base, nodes: [], links: [], error: raw })!;
    assert.equal(
      busy.text,
      `${head}: Der Koordinator ist gerade beschäftigt. In ein paar Minuten erneut abrufen. `
        + 'Bleibt der Fehler, das Protokoll von Zigbee2MQTT prüfen.',
      raw,
    );
    assert.equal(busy.detail, `Meldung von Zigbee2MQTT: ${raw}`);
  }
  // Ähnliche Wörter, aber keine dieser Ursachen: allgemeiner Satz ohne Vermutung, Rohtext als Detail.
  const general = `${head}. In ein paar Minuten erneut abrufen. Bleibt der Fehler, das Protokoll von Zigbee2MQTT prüfen.`;
  // Eine Zeitangabe ohne Anfragebeschreibung ist keine Zeitüberschreitung; „Timeout“, auf das ein Wort
  // folgt, auch nicht („Timeout setting …“).
  for (const raw of [
    'Router busy', 'Invalid timeout setting', 'Something unexpected', 'disconnected after 1000ms',
    'Failed to execute networkmap: Timeout setting is invalid',
  ]) {
    const other = pageNotice({ ...base, nodes: [], error: raw })!;
    assert.equal(other.text, general, raw);
    assert.doesNotMatch(other.text, /Koordinator|rechtzeitig|beschäftigt|Meist/, raw);
    assert.equal(other.detail, `Meldung von Zigbee2MQTT: ${raw}`);
  }
  // Ohne Rohtext: sagt, dass kein Grund genannt wurde, und kein Detail (kein „ohne Angabe“, kein „null“).
  const bare = pageNotice({ ...base, error: null })!;
  assert.equal(
    bare.text,
    `${head} und hat keinen Grund genannt. In ein paar Minuten erneut abrufen. Bleibt der Fehler, das Protokoll `
      + 'von Zigbee2MQTT prüfen. Angezeigt wird die ältere Karte.',
  );
  assert.equal(bare.detail ?? null, null);
  for (const n of [late, bare]) assert.match(n.text, WAY);
});

test('Eigener Fehler von thermoctl (Antwort zu groß): thermoctl als Quelle, Grund und Weg, nicht als Meldung von Zigbee2MQTT', () => {
  const base: ZigbeeMap = {
    ...fixture('error'), error: 'Antwort zu groß', error_source: 'thermoctl', error_code: 'response_too_large',
  };
  const big = pageNotice(base)!;
  assert.equal(big.tone, 'error');
  assert.equal(
    big.text,
    'thermoctl hat die Antwort von Zigbee2MQTT verworfen: Sie ist größer, als thermoctl für eine Netzkarte '
      + 'zulässt (Datenmenge, Zahl der Geräte oder der Verbindungen). Eine gekürzte Karte sähe vollständig aus, '
      + 'deshalb übernimmt thermoctl sie nicht. In ein paar Minuten erneut abrufen. Bleibt der Fehler, das '
      + 'Protokoll von thermoctl prüfen. Angezeigt wird die ältere Karte.',
  );
  assert.equal(big.detail, 'Meldung von thermoctl: Antwort zu groß');
  assert.doesNotMatch(`${big.text} ${big.detail}`, /Meldung von Zigbee2MQTT|Zigbee2MQTT konnte/);
  // Erkannt wird am Code, nicht am Wortlaut: anderer Text, derselbe Code, dieselbe Erklärung.
  const reworded = pageNotice({ ...base, error: 'Response too large' })!;
  assert.equal(reworded.text, big.text);
  assert.equal(reworded.detail, 'Meldung von thermoctl: Response too large');
  // Ein anderer eigener Fehler: ebenfalls thermoctl als Quelle, ohne erfundene Ursache.
  // Derselbe Wortlaut ohne den Code gilt nicht als Größenfehler.
  const other = pageNotice({ ...base, nodes: [], error: 'Antwort zu groß', error_code: null })!;
  assert.equal(
    other.text,
    'thermoctl hat die Antwort von Zigbee2MQTT nicht übernommen. In ein paar Minuten erneut abrufen. '
      + 'Bleibt der Fehler, das Protokoll von thermoctl prüfen.',
  );
  assert.equal(other.detail, 'Meldung von thermoctl: Antwort zu groß');
});

test('MQTT aus: nennt den Weg zu „Verbindungen“ als Link, wer dort nicht hindarf, bekommt den Weg in Worten', () => {
  const off = fixture('mqtt-off');
  const admin = pageNotice(off, Date.now(), { connections: true })!;
  assert.equal(admin.tone, 'warn');
  assert.equal(
    admin.text,
    'MQTT ist nicht eingerichtet oder nicht verbunden. Ohne MQTT kann thermoctl die Netzkarte nicht bei '
      + 'Zigbee2MQTT anfragen. MQTT wird in den Einstellungen des Servers eingetragen; was eingeschaltet ist '
      + 'und was fehlt, steht unter ',
  );
  assert.deepEqual(admin.link, { label: 'System & Betrieb › Verbindungen', to: '/system/verbindungen', after: ' im Abschnitt „Zigbee2MQTT“.' });
  const reader = pageNotice(off, Date.now(), { connections: false })!;
  assert.equal(reader.link ?? null, null);
  assert.equal(
    reader.text,
    'MQTT ist nicht eingerichtet oder nicht verbunden. Ohne MQTT kann thermoctl die Netzkarte nicht bei '
      + 'Zigbee2MQTT anfragen. Eingerichtet wird MQTT in den Einstellungen des Servers, unter '
      + 'System & Betrieb › Verbindungen; diese Seite öffnet nur die Person, die die Anlage verwaltet.',
  );
  // Ohne Angabe gilt: kein Link (nie ein Link auf eine Seite, die die Person nicht öffnen darf).
  assert.equal(pageNotice(off)!.link ?? null, null);
});

test('Leere Karte: ohne Fachwort „Knoten“, mit möglichem Grund und nächstem Schritt', () => {
  assert.equal(
    EMPTY_MAP_TEXT,
    'Zigbee2MQTT hat eine Karte ohne Geräte geliefert. Meist sind noch keine Geräte gekoppelt: '
      + 'Geräte in Zigbee2MQTT koppeln und die Karte danach neu abrufen.',
  );
  assert.doesNotMatch(EMPTY_MAP_TEXT, /Knoten/);
});

test('Quelle der Karte: externes Zigbee2MQTT mit Hostname, sonst diese Anlage', () => {
  assert.equal(sourceText({ kind: 'external', host: 'z2m.example.invalid' }), 'Quelle: externes Zigbee2MQTT (z2m.example.invalid)');
  assert.equal(sourceText({ kind: 'local', host: null }), 'Quelle: Zigbee2MQTT dieser Anlage');
  assert.equal(sourceText(fixture('ok').source), 'Quelle: Zigbee2MQTT dieser Anlage');
});

// Koordinatorsymbol bei 281–319 (Mitte 300) in einem 600 px breiten Inhalt, Bereich 300 px breit.
const C = { x0: 281, x1: 319 };

test('Anfangsausschnitt (Runde 5): ohne schwache Knoten oder wenn sie mittig schon ganz zu sehen sind, steht der Koordinator in der Mitte', () => {
  // mittig heißt scrollLeft 150.
  assert.equal(initialScrollLeft(300, 600, C, []), 150);
  assert.equal(initialScrollLeft(300, 600, C, [{ x0: 160, x1: 440 }]), 150);
});

test('Anfangsausschnitt (Runde 5): ein schwacher Knoten links außerhalb wird mit der kleinsten Verschiebung ganz gezeigt', () => {
  // Abnahmenetz „lange Namen“ auf 390 px: beide schwachen Knoten links vom Koordinator.
  const left = initialScrollLeft(300, 600, C, [{ x0: 40, x1: 180 }, { x0: 30, x1: 290 }]);
  assert.equal(left, 30, 'linker Rand des linken Knotens');
  // rechts außerhalb: rechter Rand bündig
  assert.equal(initialScrollLeft(300, 600, C, [{ x0: 420, x1: 520 }]), 220);
});

test('Anfangsausschnitt (Codex-Review): das Koordinatorsymbol bleibt ganz sichtbar, dann so viele schwache Knoten wie möglich', () => {
  // Befund aus dem Review: Symbol 281–319, schwache Knoten 480–560 und 570–596. Beide schwachen
  // zusammen (480–596) passen nur ohne den Koordinator hinein; bisher kam scrollLeft 296 heraus,
  // das schneidet 15 px vom Symbol ab. Richtig: Symbol und der schwächste Knoten, also 260.
  const left = initialScrollLeft(300, 600, C, [{ x0: 480, x1: 560 }, { x0: 570, x1: 596 }]);
  assert.ok(left <= C.x0 && left + 300 >= C.x1, `Koordinator ganz sichtbar, scrollLeft ${left}`);
  assert.equal(left, 260);
});

test('Anfangsausschnitt (Runde 5): passen nicht alle schwachen Knoten zusammen hinein, zählen die schwächsten zuerst', () => {
  // Der erste (schwächste) liegt rechts, der zweite links; mit dem Koordinator zusammen zu breit.
  const weak = [{ x0: 450, x1: 560 }, { x0: 40, x1: 150 }];
  assert.equal(initialScrollLeft(300, 600, C, weak), 260);
  assert.equal(initialScrollLeft(300, 600, C, [...weak].reverse()), 40);
  // Ein einzelner Knoten, der mit dem Koordinator nicht in den Bereich passt, wird übersprungen.
  assert.equal(initialScrollLeft(300, 600, C, [{ x0: 0, x1: 400 }, { x0: 500, x1: 560 }]), 260);
  assert.equal(initialScrollLeft(300, 600, C, [{ x0: 480, x1: 590 }, { x0: 10, x1: 120 }]), 150);
  // Nur wenn schon das Symbol breiter ist als der Bereich, zählen die schwachen Knoten allein.
  assert.equal(initialScrollLeft(300, 600, { x0: 100, x1: 500 }, [{ x0: 500, x1: 560 }]), 260);
});

test('Anfangsausschnitt (Codex-Review): gerundet wird zur sicheren Seite, ein bündiger Knoten bleibt ganz', () => {
  // Linker Rand bei 30,6: scrollLeft 31 schnitte 0,4 px ab, also abrunden.
  assert.equal(initialScrollLeft(300, 600, C, [{ x0: 30.6, x1: 100 }]), 30);
  // Rechter Rand bei 549,4: scrollLeft 249 schnitte ab (249 + 300 < 549,4), also aufrunden.
  assert.equal(initialScrollLeft(300, 600, C, [{ x0: 500, x1: 549.4 }]), 250);
  // Auch das Koordinatorsymbol selbst: rechter Rand 320,6 verlangt scrollLeft ≥ 20,6, der schwache
  // Knoten links ab 21,4 verlangt ≤ 21,4 — ganzzahlig geht nur 21.
  assert.equal(initialScrollLeft(300, 600, { x0: 290, x1: 320.6 }, [{ x0: 21.4, x1: 100 }]), 21);
  // Ohne schwache Knoten: normal gerundete Mitte.
  assert.equal(initialScrollLeft(300, 600, { x0: 280.2, x1: 320.4 }, []), 150);
});

test('Anfangsausschnitt (Runde 5): nie außerhalb des Inhalts, auch nicht ohne Überstand', () => {
  assert.equal(initialScrollLeft(300, 600, { x0: 10, x1: 30 }, []), 0);
  assert.equal(initialScrollLeft(300, 600, { x0: 580, x1: 600 }, []), 300);
  assert.equal(initialScrollLeft(300, 300, { x0: 140, x1: 160 }, [{ x0: 0, x1: 120 }]), 0);
  assert.equal(initialScrollLeft(300, 200, { x0: 90, x1: 110 }, []), 0);
});

/** Bereich wie im Browser: Breite, Inhaltsbreite, Verschiebung; zählt, wie oft der Ausschnitt gesetzt wird. */
function area(clientWidth: number, scrollWidth: number) {
  const a = { clientWidth, scrollWidth, sets: 0, _left: 0 };
  return Object.defineProperty(a, 'scrollLeft', {
    get: () => a._left,
    set: (v: number) => { a.sets += 1; a._left = v; },
  }) as typeof a & { scrollLeft: number };
}

test('Anfangsausschnitt (Codex-Review): gesetzt, sobald der Bereich erstmals eine Breite hat und verschiebbar ist', () => {
  // Erste Messung mit Breite 0 (noch nicht gelegt): nichts setzen.
  const el = area(0, 0);
  const a = initialAlignment(el, () => 260);
  assert.equal(a.measure(), false);
  assert.equal(el.sets, 0);
  // Größenänderung: Breite da, aber alles passt hinein — nicht verschiebbar, nichts setzen.
  el.clientWidth = 934;
  el.scrollWidth = 934;
  assert.equal(a.measure(), false);
  assert.equal(el.sets, 0);
  // Fenster schmaler: jetzt verschiebbar, der Anfangsausschnitt kommt genau jetzt.
  el.clientWidth = 300;
  el.scrollWidth = 600;
  assert.equal(a.measure(), true);
  assert.equal(el.scrollLeft, 260);
  assert.equal(el.sets, 1);
  // Weitere Messungen (Größenänderung, neu geladene Karte) verschieben nicht mehr.
  el.clientWidth = 320;
  assert.equal(a.measure(), true);
  assert.equal(el.sets, 1);
});

test('Anfangsausschnitt (Codex-Review): nach eigenem Verschieben des Nutzers springt der Ausschnitt nicht mehr', () => {
  const el = area(300, 600);
  let wanted = 260;
  const a = initialAlignment(el, () => wanted);
  assert.equal(a.measure(), true);
  assert.equal(el.scrollLeft, 260);
  el.scrollLeft = 12; // Nutzer
  a.userScrolled();
  wanted = 100; // neue Karte, andere Lage
  assert.equal(a.measure(), true);
  assert.equal(el.scrollLeft, 12);
  // Hat der Nutzer schon vor dem ersten Setzen verschoben, bleibt es ebenfalls dabei.
  // (Verschieben kann der Nutzer nur einen verschiebbaren Bereich, also schon mit Breite.)
  const el2 = area(300, 600);
  const b = initialAlignment(el2, () => 260);
  b.userScrolled();
  assert.equal(b.measure(), true);
  assert.equal(el2.sets, 0);
});

/** Verdrahtung wie in ZigbeePage.svelte: Scroll-Ereignisse gehen an den Erkenner, nur echte
 *  Eingaben (Rad, Zeiger, Tasten) machen daraus eigenes Verschieben. Uhr von außen gestellt. */
function wired(el: ReturnType<typeof area>, target = 260) {
  const clock = { t: 0 };
  const a = initialAlignment(el, () => target);
  const d = userScrollDetector(() => a.userScrolled(), () => clock.t);
  return { a, d, clock };
}

test('Anfangsausschnitt (Codex-Kreuzreview Runde 7): 390 → 1280 → 390 setzt den Anfangsausschnitt erneut', () => {
  const el = area(300, 600);
  const { a, d, clock } = wired(el);
  assert.equal(a.measure(), true);
  assert.equal(el.scrollLeft, 260);
  d.wheel(); // der Nutzer verschiebt per Rad, solange der Bereich verschiebbar ist
  el.scrollLeft = 40;
  d.scroll();
  // Fenster breit: alles passt, der Browser setzt scrollLeft auf 0 und meldet dabei ein Scrollen.
  clock.t += 5_000;
  el.clientWidth = 934;
  el.scrollWidth = 934;
  assert.equal(a.measure(), false);
  el.scrollLeft = 0;
  d.scroll();
  // Wieder schmal: Ohne neuen Anfangsausschnitt stünde der Bereich am linken Rand.
  el.clientWidth = 300;
  el.scrollWidth = 600;
  const before = el.sets;
  assert.equal(a.measure(), true);
  assert.equal(el.scrollLeft, 260);
  assert.equal(el.sets, before + 1);
  // Danach gilt wieder: einmal gesetzt, eigenes Verschieben bleibt.
  d.key('ArrowLeft');
  el.scrollLeft = 12;
  d.scroll();
  assert.equal(a.measure(), true);
  assert.equal(el.scrollLeft, 12);
});

test('Anfangsausschnitt (Codex-Nachprüfung Runde 7): das Zurücksetzen des Browsers kommt erst nach dem erneuten Verkleinern', () => {
  // Reihenfolge in Chromium bei schnellem 390 → breit → 390: Messung (passt), Fenster wieder schmal,
  // DANN erst das Scroll-Ereignis des Zurücksetzens auf 0, dann die nächste Messung.
  const el = area(300, 600);
  const { a, d, clock } = wired(el);
  a.measure();
  clock.t += 5_000;
  el.clientWidth = 934;
  el.scrollWidth = 934;
  assert.equal(a.measure(), false);
  el.clientWidth = 300; // schon wieder schmal, also verschiebbar ...
  el.scrollWidth = 600;
  el.scrollLeft = 0; // ... und jetzt erst meldet der Browser sein Zurücksetzen
  d.scroll();
  assert.equal(a.measure(), true);
  assert.equal(el.scrollLeft, 260, 'kein eigenes Verschieben: der Anfangsausschnitt kommt');
});

test('Eigenes Verschieben (Codex-Nachprüfung Runde 7): nur nach echter Eingabe am Bereich', () => {
  let user = 0;
  const clock = { t: 10_000 };
  const d = userScrollDetector(() => { user += 1; }, () => clock.t);
  d.scroll(); // gesetzt vom Programm oder vom Browser zurückgesetzt
  assert.equal(user, 0);
  for (const key of ['a', 'ArrowUp', 'ArrowDown', 'Tab']) { // verschieben nicht seitlich
    d.key(key);
    d.scroll();
    assert.equal(user, 0, key);
  }
  for (const key of ['ArrowLeft', 'ArrowRight', 'PageUp', 'PageDown', 'Home', 'End']) {
    const n = user;
    d.key(key);
    d.scroll();
    assert.equal(user, n + 1, key);
    clock.t += USER_INPUT_WINDOW_MS + 1;
  }
  assert.equal(user, 6);
  // Rad: das folgende Scrollen zählt, eines lange danach nicht mehr (etwa Zurücksetzen nach Resize).
  d.wheel();
  clock.t += USER_INPUT_WINDOW_MS;
  d.scroll();
  assert.equal(user, 7);
  // Jedes gezählte Scrollen hält das Fenster noch SCROLL_SLIDE_MS offen (Nachlauf), danach ist es zu.
  clock.t += SCROLL_SLIDE_MS + 1;
  d.scroll();
  assert.equal(user, 7);
  // Loslassen eines Zeigers, der nicht auf dem Bereich gedrückt wurde (Klick anderswo), zählt nicht.
  clock.t += 60_000;
  d.pointer(false);
  d.scroll();
  assert.equal(user, 7);
  // Zeiger (Ziehen am Balken, Wischen): solange gedrückt, zählt jedes Scrollen; kurz danach noch
  // (Nachlauf beim Wischen), später nicht mehr.
  d.pointer(true);
  clock.t += 30_000;
  d.scroll();
  assert.equal(user, 8);
  d.pointer(false);
  d.scroll();
  assert.equal(user, 9);
  clock.t += USER_INPUT_WINDOW_MS + 1;
  d.scroll();
  assert.equal(user, 9);
});

test('Eigenes Verschieben (Codex-Nachprüfung zu 69407f26): eine Größenänderung schließt das Eingabefenster', () => {
  // Taste, dann sofort schnelles Breit–Schmal: Das Zurücksetzen des Browsers fällt in die Sekunde
  // nach der Taste, ist aber kein Verschieben durch den Nutzer.
  for (const input of ['ArrowRight', 'wheel', 'pointer'] as const) {
    let user = 0;
    const clock = { t: 10_000 };
    const d = userScrollDetector(() => { user += 1; }, () => clock.t);
    if (input === 'wheel') d.wheel();
    else if (input === 'pointer') { d.pointer(true); d.pointer(false); }
    else d.key(input);
    clock.t += 300;
    d.resized();
    d.scroll();
    assert.equal(user, 0, input);
    // Neue Eingabe danach zählt wieder.
    d.wheel();
    d.scroll();
    assert.equal(user, 1, input);
  }
});

test('Eigenes Verschieben (Codex-Nachprüfung zu 69407f26): Wischen zählt von touchstart bis zum Ende des Nachlaufs', () => {
  // Reihenfolge in Chromium: touchstart, pointerdown, kurz darauf pointercancel (der Browser
  // übernimmt das Wischen), Scrollen, erst etwa 1,5 s später touchend, danach Nachlauf.
  let user = 0;
  const clock = { t: 10_000 };
  const d = userScrollDetector(() => { user += 1; }, () => clock.t);
  d.touch(true);
  d.pointer(true);
  clock.t += 50;
  d.pointer(false); // pointercancel
  let expected = 0;
  for (let i = 0; i < 100; i += 1) { // 1,6 s Wischen mit dem Finger auf dem Bereich
    clock.t += 16;
    d.scroll();
    expected += 1;
  }
  assert.equal(user, expected, 'auch mehr als eine Sekunde nach pointercancel');
  d.touch(false); // touchend
  for (let i = 0; i < 125; i += 1) { // 2 s Nachlauf, ein Scroll-Ereignis je Bild
    clock.t += 16;
    d.scroll();
    expected += 1;
  }
  assert.equal(user, expected, 'Nachlauf länger als eine Sekunde zählt, solange er anhält');
  clock.t += SCROLL_SLIDE_MS + 1; // Nachlauf vorbei, danach kommt nichts mehr von selbst
  d.scroll();
  assert.equal(user, expected);
  // touchend ohne Berührung des Bereichs (anderswo gewischt) öffnet nichts.
  clock.t += 60_000;
  d.touch(false);
  d.scroll();
  assert.equal(user, expected);
  // Eine Größenänderung während des Nachlaufs schließt das Fenster (Zurücksetzen des Browsers).
  d.touch(true);
  d.touch(false);
  d.scroll();
  assert.equal(user, expected + 1);
  d.resized();
  d.scroll();
  assert.equal(user, expected + 1);
});

test('Anfangsausschnitt (Codex-Nachprüfung zu 69407f26): ArrowDown, dann schnelles Breit–Schmal, der Ausschnitt kommt wieder', () => {
  const el = area(300, 600);
  const { a, d, clock } = wired(el);
  a.measure();
  clock.t += 5_000;
  d.key('ArrowDown');
  clock.t += 300;
  el.clientWidth = 934; // breit: alles passt
  el.scrollWidth = 934;
  d.resized();
  assert.equal(a.measure(), false);
  el.clientWidth = 300; // schon wieder schmal ...
  el.scrollWidth = 600;
  el.scrollLeft = 0; // ... und jetzt erst das Zurücksetzen des Browsers
  d.scroll();
  d.resized();
  assert.equal(a.measure(), true);
  assert.equal(el.scrollLeft, 260);
});

test('Anfangsausschnitt (Codex-Nachprüfung Runde 7): schon 1 px Überstand ist verschiebbar, eigenes Verschieben bleibt', () => {
  const el = area(300, 301);
  const { a, d } = wired(el, 1);
  assert.equal(a.measure(), true, '1 px Überstand ist verschiebbar');
  assert.equal(el.scrollLeft, 1);
  d.wheel();
  el.scrollLeft = 0; // Nutzer von 1 auf 0
  d.scroll();
  el.clientWidth = 280; // Fenster weiter schmaler
  el.scrollWidth = 301;
  assert.equal(a.measure(), true);
  assert.equal(el.scrollLeft, 0, 'die Lage des Nutzers wird nicht überschrieben');
});

test('Maßstab (Runde 5): die kleinste Schrift im Diagramm (13 Einheiten) bleibt bei mindestens 11 px', () => {
  assert.ok(13 * DIAGRAM_MIN_SCALE >= 11 - 1e-9);
  assert.ok(DIAGRAM_MIN_SCALE < 11 / 12, 'kleiner als zuvor: große Netze passen eher ohne Verschieben');
});

test('Vorlesetext des Diagramms (Codex-Kreuzreview Runde 7): Einzahl und Mehrzahl für Geräte und Verbindungen', () => {
  const sum = (nodes: number, links: number, weak_links: number, weak_nodes: number) =>
    ({ nodes, routers: 0, end_devices: 0, links, weak_links, weak_nodes });
  assert.equal(
    diagramLabel(sum(12, 14, 2, 2)),
    'Netzdiagramm mit 12 Geräten und 14 Verbindungen, 2 schwache Verbindungen, 2 schwache Geräte. '
      + 'Alle Geräte stehen in der Liste darunter.',
  );
  assert.equal(
    diagramLabel(sum(2, 1, 1, 1)),
    'Netzdiagramm mit 2 Geräten und 1 Verbindung, 1 schwache Verbindung, 1 schwaches Gerät. '
      + 'Alle Geräte stehen in der Liste darunter.',
  );
  assert.equal(
    diagramLabel(sum(1, 0, 0, 0)),
    'Netzdiagramm mit 1 Gerät und 0 Verbindungen, 0 schwache Verbindungen, 0 schwache Geräte. '
      + 'Alle Geräte stehen in der Liste darunter.',
  );
});

test('Raumbeschriftung in der Geräteliste (Abnahme Runde 8): „Raum:“ bei einem Raum, sonst „Räume:“', () => {
  assert.equal(roomsLabel(1), 'Raum:');
  assert.equal(roomsLabel(2), 'Räume:');
  assert.equal(roomsLabel(3), 'Räume:');
  // Ohne Raum steht „—“ dahinter; „Räume: —“ wie die Spaltenüberschrift „Räume“.
  assert.equal(roomsLabel(0), 'Räume:');
  // Jeder Knoten der Fixtures bekommt die Form, die zu seiner Raumzahl passt.
  for (const n of fixture('ok').nodes) assert.equal(roomsLabel(n.rooms.length), n.rooms.length === 1 ? 'Raum:' : 'Räume:');
});
