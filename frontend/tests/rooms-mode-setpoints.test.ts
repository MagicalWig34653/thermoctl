import assert from 'node:assert/strict';
import { serverErrorText } from '../src/lib/states.ts';
import { test } from 'node:test';
import { createApi } from '../src/lib/api.ts';
import { modeDraftChanged, modeSetpointChanges, partialSaveMessage } from '../src/lib/rooms/logic.ts';
import type { ModeSetpoint } from '../src/lib/rooms/types.ts';

// „Temperaturen je Modus“ hat einen Speichern-Knopf für den ganzen Block (Karte 9FE0676D):
// der Helfer sammelt alle geänderten Felder und prüft sie vorab, damit nicht die Hälfte
// gespeichert wird und die andere Hälfte an einer Tippfehler-Eingabe scheitert.

const modes: ModeSetpoint[] = [
  { mode_id: 1, code: 'tag', name: 'Tag', temperature_c: '21.00', is_current: true, notice: null, zero_refused: null },
  { mode_id: 2, code: 'nacht', name: 'Nacht', temperature_c: '17.00', is_current: false, notice: null, zero_refused: null },
  { mode_id: 3, code: 'abwesend', name: 'Abwesend', temperature_c: null, is_current: false, notice: null, zero_refused: null },
];

test('ohne Entwurf gibt es nichts zu speichern', () => {
  assert.deepEqual(modeSetpointChanges(modes, {}), { changes: [], invalid: [] });
  assert.deepEqual(modeSetpointChanges(modes, { 1: undefined }), { changes: [], invalid: [] });
});

test('alle geänderten Felder werden in Reihenfolge der Modi gesammelt', () => {
  const result = modeSetpointChanges(modes, { 3: '16', 1: ' 21,5 ' });
  assert.deepEqual(result, {
    changes: [
      { modeId: 1, value: '21.5' },
      { modeId: 3, value: '16' },
    ],
    invalid: [],
  });
});

test('ein unverändert zurückgetippter Wert wird nicht erneut gesendet', () => {
  assert.deepEqual(modeSetpointChanges(modes, { 1: '21,0', 2: '17' }), { changes: [], invalid: [] });
});

test('eine ungültige Eingabe sperrt das Speichern des ganzen Blocks und nennt das Feld', () => {
  const result = modeSetpointChanges(modes, { 1: '22', 2: 'warm', 3: '' });
  assert.deepEqual(result.changes, []);
  assert.deepEqual(result.invalid, [
    { modeId: 2, message: 'Bitte eine Temperatur wie 21,5 eingeben.' },
    { modeId: 3, message: 'Bitte eine Temperatur eingeben.' },
  ]);
});

test('Entwürfe zu Modi, die es nicht mehr gibt, werden übergangen', () => {
  assert.deepEqual(modeSetpointChanges(modes, { 99: '20' }), { changes: [], invalid: [] });
});

// Offene Änderungen sind am Feld zu sehen (Abnahme f-7137afa3, B3): markiert wird nur, was
// sich vom gespeicherten Wert unterscheidet oder ungültig ist.
test('ein Feld ohne Entwurf oder mit gleichem Wert gilt nicht als geändert', () => {
  assert.equal(modeDraftChanged('21.00', undefined), false);
  assert.equal(modeDraftChanged('21.00', '21,0'), false);
  assert.equal(modeDraftChanged('21.00', ' 21 '), false);
  assert.equal(modeDraftChanged(null, ''), false);
  assert.equal(modeDraftChanged(null, '  '), false);
});

test('ein anderer, ungültiger oder geleerter Wert gilt als geändert', () => {
  assert.equal(modeDraftChanged('21.00', '21,5'), true);
  assert.equal(modeDraftChanged('21.00', 'warm'), true);
  assert.equal(modeDraftChanged('21.00', ''), true);
  assert.equal(modeDraftChanged(null, '16'), true);
});

test('Teilfehler nennt gespeicherte und nicht gespeicherte Modi (Karte D783E1E4)', () => {
  assert.equal(partialSaveMessage(['Komfort'], ['Nacht'], false), 'Komfort gespeichert, Nacht nicht.');
  assert.equal(
    partialSaveMessage(['Tag', 'Komfort'], ['Nacht', 'Frost', 'Eco'], false),
    'Tag und Komfort gespeichert, Nacht, Frost und Eco nicht.',
  );
});

test('bei einem Netzfehler heißt es nicht, der Wert sei nicht angekommen', () => {
  assert.equal(partialSaveMessage(['Tag'], ['Nacht'], true), 'Tag gespeichert, Nacht unklar.');
  assert.equal(partialSaveMessage(['Tag'], ['Nacht', 'Eco'], true), 'Tag gespeichert, Nacht unklar, Eco nicht.');
});

test('ein Serverfehler ohne Meldung zeigt nie die rohe Statuszeile', async () => {
  const api = createApi({
    fetch: async () => new Response('Internal Server Error', { status: 500, statusText: 'Internal Server Error' }),
    prefix: '',
    cookies: () => '',
  });
  await assert.rejects(api.put('/x', {}), { message: serverErrorText(500) });
});

// 0 °C beim Frostschutz (Karte F4821F93): der Hinweis kommt vom Server, das Formular hält den
// ganzen Block zurück wie bei jeder anderen ungültigen Eingabe.
const frost: ModeSetpoint = { mode_id: 4, code: 'frostschutz', name: 'Frostschutz', temperature_c: '5.00', is_current: false, notice: null, zero_refused: '0 °C geht nicht' };

for (const zero of ['0', '0,0', ' 0 ']) {
  test(`0 als Frostschutz („${zero}“) sperrt das Speichern des ganzen Blocks`, () => {
    assert.deepEqual(modeSetpointChanges([...modes, frost], { 1: '22', 4: zero }), {
      changes: [],
      invalid: [{ modeId: 4, message: '0 °C geht nicht' }],
    });
  });
}

test('eine gespeicherte 0 lässt sich nicht noch einmal bestätigen, aber ändern', () => {
  const stored = { ...frost, temperature_c: '0.00' };
  assert.equal(modeSetpointChanges([stored], { 4: '0' }).invalid.length, 1);
  assert.deepEqual(modeSetpointChanges([stored], { 4: '0,5' }).changes, [{ modeId: 4, value: '0.5' }]);
});

test('0 bleibt in jedem anderen Modus erlaubt', () => {
  assert.deepEqual(modeSetpointChanges(modes, { 1: '0' }).changes, [{ modeId: 1, value: '0' }]);
});
