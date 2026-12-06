// UX-Prüfung 2026-12-05, U14/U16/U20/U22: gemeinsame Texte für Leer-, Lade- und Fehlerzustände.
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { readdirSync, readFileSync, statSync } from 'node:fs';
import { join } from 'node:path';
import { createApi } from '../src/lib/api.ts';
import { createKioskClient } from '../src/lib/kiosk/client.ts';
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
  const plan = noRoomsState('wochenplaene', true);
  assert.equal(plan.title, 'Noch keine Räume angelegt');
  assert.match(plan.text, /Wochenplan gehört zu einem Raum/);
  assert.equal(plan.actionLabel, 'Ersten Raum anlegen');
  assert.equal(plan.actionPath, '/uebersicht/raeume?neu=1');
  const verlauf = noRoomsState('verlauf', true);
  assert.match(verlauf.text, /Verlauf/);
  assert.doesNotMatch(verlauf.text, /für dein Konto/i);
  assert.equal(verlauf.actionPath, '/uebersicht/raeume?neu=1');
});

test('U14: ohne Zugang zur Raumliste steht, wen man fragt, und es gibt keinen Knopf', () => {
  const state = noRoomsState('wochenplaene', false);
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
  assert.match(clientErrorText(404), /nicht gefunden/);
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
