// UX-Prüfung 2026-12-05, U14/U16/U20/U22: gemeinsame Texte für Leer-, Lade- und Fehlerzustände.
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { readdirSync, readFileSync, statSync } from 'node:fs';
import { join } from 'node:path';
import { createApi, ApiError } from '../src/lib/api.ts';
import { accessFailure } from '../src/lib/access/errors.ts';
import { deviceFailure, failureText } from '../src/lib/devices/errors.ts';
import { toFailure, shouldReload } from '../src/lib/rooms/logic.ts';
import { OFFLINE_WRITE_MESSAGE } from '../src/lib/connection.ts';
import { patchOf } from '../src/lib/zones/logic.ts';
import { createKioskClient, KioskError } from '../src/lib/kiosk/client.ts';
import { describeFailure } from '../src/lib/kiosk/logic.ts';
import { noRoomsState, serverErrorText, clientErrorText, errorDetail, canOpenRoomList, LOADING_TEXT } from '../src/lib/states.ts';

const ROH = /Internal Server Error|Interner Fehler|Bad Gateway|Service Unavailable|HTTP 5/i;

function apiAnswering(status: number, body: string, statusText: string) {
  return createApi({
    fetch: (async () => new Response(body, { status, statusText })) as unknown as typeof fetch,
    prefix: '',
    cookies: () => '',
  });
}

test('U20: serverErrorText nennt, was passiert ist und was zu tun ist, ohne Rohtext', () => {
  const text = serverErrorText(500);
  assert.doesNotMatch(text, ROH);
  assert.match(text, /noch einmal/);
  assert.match(text, /Person, die die Anlage betreut/);
  assert.match(text, /500/);
});

test('U20: eine rohe 5xx-Antwort ohne JSON zeigt den deutschen Text', async () => {
  for (const status of [500, 502, 503]) {
    const api = apiAnswering(status, 'Internal Server Error', 'Internal Server Error');
    await assert.rejects(api.get('/x'), (e: Error) => e.message === serverErrorText(status));
  }
});

test('U20: die Standardmeldungen im JSON werden ebenfalls ersetzt, eigene Meldungen bleiben', async () => {
  for (const detail of ['Internal Server Error', 'Interner Fehler', 'Bad Gateway']) {
    const api = apiAnswering(500, JSON.stringify({ detail }), 'x');
    await assert.rejects(api.get('/x'), (e: Error) => e.message === serverErrorText(500));
  }
  const own = apiAnswering(500, JSON.stringify({ detail: 'Die Datenbank ist gesperrt.' }), 'x');
  await assert.rejects(own.get('/x'), (e: Error) => e.message === 'Die Datenbank ist gesperrt.');
});

test('U20: der Kiosk-Client zeigt keine rohe Statuszeile', async () => {
  const client = createKioskClient({
    fetch: (async () =>
      new Response('Internal Server Error', { status: 500, statusText: 'Internal Server Error' })) as unknown as typeof fetch,
    prefix: '',
    cookies: () => '',
  });
  await assert.rejects(client.state(), (e: Error) => e.message === serverErrorText(500));
});

test('U14: leere Anlage nennt den nächsten Schritt je Ansicht', () => {
  const plan = noRoomsState('wochenplaene', true, true);
  assert.equal(plan.title, 'Noch kein Raum eingerichtet');
  assert.match(plan.text, /Wochenplan gehört zu einem Raum/);
  assert.equal(plan.actionLabel, 'Ersten Raum anlegen');
  assert.equal(plan.actionPath, '/uebersicht/raeume?neu=1');
  const verlauf = noRoomsState('verlauf', true, true);
  assert.match(verlauf.text, /Verlauf/);
  assert.doesNotMatch(verlauf.text, /für dein Konto/i);
  assert.equal(verlauf.actionPath, '/uebersicht/raeume?neu=1');
});

test('U14: ohne Zugang zur Raumliste steht, wen man fragt, und es gibt keinen Knopf', () => {
  const state = noRoomsState('wochenplaene', false, false);
  assert.equal(state.actionLabel, null);
  assert.equal(state.actionPath, null);
  assert.match(state.text, /Person, die die Anlage verwaltet/);
  // B4: Ohne Raumliste weiß man nicht, ob es keinen Raum gibt oder keiner freigegeben ist.
  assert.equal(state.title, 'Noch kein Raum für dein Konto sichtbar');
  assert.match(state.text, /noch kein Raum angelegt|nicht freigegeben/);
});

test('U14: Raumliste erreichbar nur, wenn die Navigation sie führt', () => {
  assert.equal(canOpenRoomList([{ path: '/zones', label: 'Zonen', section: 'x' }]), true);
  assert.equal(canOpenRoomList([]), false);
});

test('U16: Ladetext ist einheitlich', () => {
  assert.equal(LOADING_TEXT, 'Wird geladen …');
});

test('B1: Fehler ohne JSON außerhalb von 5xx erscheinen deutsch, nie als Statuszeile', async () => {
  for (const [status, statusText] of [[404, 'Not Found'], [413, 'Payload Too Large'], [400, 'Bad Request'], [408, ''], [429, 'Too Many Requests']] as const) {
    const api = apiAnswering(status, 'plain', statusText);
    await assert.rejects(api.get('/x'), (e: Error) =>
      e.message === clientErrorText(status) && !/Not Found|Too Large|Bad Request|Too Many|HTTP \d/.test(e.message));
  }
  assert.match(clientErrorText(404), /gibt es auf dem Server nicht/);
  assert.match(clientErrorText(413), /zu groß/);
  assert.equal(errorDetail(404, 'Dieser Raum existiert nicht.'), 'Dieser Raum existiert nicht.');
});

test('B1: der Kiosk-Client übersetzt auch 4xx ohne JSON', async () => {
  const client = createKioskClient({
    fetch: (async () => new Response('x', { status: 404, statusText: 'Not Found' })) as unknown as typeof fetch,
    prefix: '',
    cookies: () => '',
  });
  await assert.rejects(client.state(), (e: Error) => e.message === clientErrorText(404));
});

function sources(dir: string): string[] {
  return readdirSync(dir).flatMap((name) => {
    const path = join(dir, name);
    return statSync(path).isDirectory() ? sources(path) : /\.(svelte|ts)$/.test(name) ? [path] : [];
  });
}

test('B2: dieselbe Sache heißt überall gleich (Wird geladen …, Erneut versuchen)', () => {
  const wrong = sources('src').filter((f) => /Lade …|Erneut laden|Funktionen erneut laden/.test(readFileSync(f, 'utf8')));
  assert.deepEqual(wrong, []);
});

test('B9: ohne Anlegerecht gibt es keinen Knopf, auch wenn die Raumliste erreichbar ist', () => {
  const state = noRoomsState('wochenplaene', true, false);
  assert.equal(state.actionLabel, null);
  assert.equal(state.actionPath, null);
  assert.equal(state.title, 'Noch kein Raum für dein Konto sichtbar');
  assert.match(state.text, /Person, die die Anlage verwaltet/);
  // Ohne Raumliste, aber mit Anlegerecht (unmöglich im Alltag): trotzdem kein toter Knopf.
  assert.equal(noRoomsState('verlauf', false, true).actionLabel, null);
});

test('B10: der 404-Text hat eine Anweisung und sagt, was fehlt', () => {
  const text = clientErrorText(404);
  assert.doesNotMatch(text, /Das wurde/);
  for (const code of [404, 415, 400]) assert.doesNotMatch(clientErrorText(code), /Lade die Seite neu/);
  assert.match(text, /gibt es auf dem Server nicht/);
});

test('B11: jede Statuszeile ohne eigene Meldung wird deutsch, auch seltene', async () => {
  for (const [status, line] of [[415, 'Unsupported Media Type'], [414, 'URI Too Long'], [412, 'Precondition Failed'], [418, "I'm a teapot"], [422, 'Unprocessable Content'], [504, 'Gateway Timeout']] as const) {
    const plain = apiAnswering(status, 'x', line);
    await assert.rejects(plain.get('/x'), (e: Error) => e.message === errorDetail(status, '') && e.message !== line);
    const json = apiAnswering(status, JSON.stringify({ detail: line }), 'x');
    await assert.rejects(json.get('/x'), (e: Error) => e.message === errorDetail(status, '') && e.message !== line);
  }
  assert.equal(errorDetail(415, 'Unsupported Media Type'), clientErrorText(415));
  assert.equal(errorDetail(412, 'Dieser Stand ist veraltet.'), 'Dieser Stand ist veraltet.');
});

test('U20: eine Antwort ohne JSON wird ohne Fachwort erklärt (App und Kiosk)', async () => {
  const fetch = (async () => new Response('<html></html>', { status: 200 })) as unknown as typeof globalThis.fetch;
  const deps = { fetch, prefix: '', cookies: () => '' };
  for (const call of [() => createApi(deps).get('/x'), () => createKioskClient(deps).state()]) {
    await assert.rejects(call(), (e: Error) => /nicht lesbar/.test(e.message) && !/JSON/.test(e.message));
  }
});

test('U20: nach einem Schreibaufruf ohne lesbare Antwort gilt der Ausgang als unklar', async () => {
  const fetch = (async () => new Response('<html></html>', { status: 200 })) as unknown as typeof globalThis.fetch;
  const deps = { fetch, prefix: '', cookies: () => 'thermoctl_csrf=a; thermoctl_kiosk_csrf=a' };
  const api = createApi(deps);
  const kiosk = createKioskClient(deps);
  for (const call of [() => api.post('/x', {}), () => api.put('/x', {}), () => api.delete('/x'), () => kiosk.boost(1)]) {
    await assert.rejects(call(), (e: Error) => /nicht lesbar.*unklar/.test(e.message) && !/noch einmal/.test(e.message));
  }
});

test('U20: der Kiosk behauptet bei unlesbarer Antwort weder „Serverfehler 200“ noch ein Scheitern', () => {
  const unreadable = new KioskError('http', 200, 'x');
  const write = describeFailure(unreadable, 'boost');
  assert.match(write.message, /nicht lesbar.*unklar/);
  assert.equal(write.refresh, true);
  assert.match(describeFailure(unreadable, 'load').message, /nicht lesbar.*weiter versucht/);
});

test('U20: nach unklarem Ausgang wird neu gelesen und nichts als sicher gescheitert gemeldet', () => {
  const unreadable = new ApiError('http', 200, 'x');
  for (const error of [unreadable, new ApiError('network', 0, 'x')]) {
    assert.equal(toFailure(error).unclear, true);
    assert.equal(deviceFailure(error).reload, true);
    assert.match(failureText(deviceFailure(error)), /Ansicht wird neu gelesen/);
    assert.equal(accessFailure(error).reload, true);
  }
  assert.equal(shouldReload(toFailure(unreadable)), true);
  // Ein Serverfehler oder ein Lesefehler ist kein unklarer Schreibausgang.
  assert.equal(toFailure(new ApiError('http', 500, 'x')).unclear, false);
  assert.equal(toFailure(unreadable, 'read').unclear, false);
  assert.equal(accessFailure(new ApiError('http', 500, 'x')).reload, false);
});

test('U20: ein offline gar nicht gesendeter Schreibaufruf ist kein unklarer Ausgang', () => {
  const failure = toFailure(new ApiError('network', 0, OFFLINE_WRITE_MESSAGE));
  assert.equal(failure.unclear, false);
  assert.equal(failure.message, OFFLINE_WRITE_MESSAGE);
});

test('U20: nach unklarem Ausgang werden nur die damals gesendeten Felder erneut mitgeschickt', () => {
  const original = { id: 1, name: 'bad', display_name: 'Bad', operating_mode: 'auto', sort_order: 0 };
  const values = { name: 'bad', display_name: 'Bad', operating_mode: 'auto', sort_order: '0' };
  // Rücknahme: der Anzeigename gleicht dem alten Stand, wird aber gesendet; die Betriebsart,
  // die inzwischen jemand anderes geändert haben kann, bleibt unberührt.
  assert.deepEqual(patchOf(values, original, ['display_name']), { display_name: 'Bad' });
  assert.deepEqual(patchOf(values, original), {});
});
