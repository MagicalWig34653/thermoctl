import assert from 'node:assert/strict';
import { test } from 'node:test';
import {
  canSaveChannel,
  channelDraft,
  draftChanged,
  fixedValueMissing,
  NOT_ASSIGNED,
  type ChannelDraft,
} from '../src/lib/devices/channel-draft';
import type { ControllerChannel } from '../src/lib/devices/types';

const saved: ControllerChannel = {
  property_name: 'remote_humidity', direction: 'write', kind: 'sensor_humidity',
  zone_id: null, source_device_id: 7, fixed_text: null, fixed_number: null, display_state: null,
};

test('ein unbelegtes Feld steht auf „Nicht belegt“ statt auf einer vorgewählten Quelle', () => {
  const draft = channelDraft(undefined, 'write');
  assert.equal(draft.kind, '');
  assert.equal(canSaveChannel(draft, 'write', undefined, 'both'), false);
});

test('ein belegtes Feld zeigt seine Quelle und lässt sich speichern', () => {
  const draft = channelDraft(saved, 'write');
  assert.deepEqual(draft, { kind: 'sensor_humidity', zone: '', source: '7', text: '', number: '' });
  assert.equal(canSaveChannel(draft, 'write', undefined, 'number'), true);
});

test('erst eine gewählte Quelle macht Speichern möglich', () => {
  const draft = channelDraft(undefined, 'write');
  draft.kind = 'sensor_humidity';
  assert.equal(canSaveChannel(draft, 'write', undefined, 'number'), true);
});

test('was ankommt, braucht wie bisher einen Raum', () => {
  const draft = channelDraft(undefined, 'read');
  draft.kind = 'zone_setpoint';
  assert.equal(canSaveChannel(draft, 'read'), false);
  draft.zone = '3';
  assert.equal(canSaveChannel(draft, 'read'), true);
});

test('Verwendung ist ohne gespeicherten Kanal „Nicht belegt“ (Karte 34308446), Gespeichertes bleibt', () => {
  const fresh = channelDraft(undefined, 'read');
  assert.equal(fresh.kind, NOT_ASSIGNED);
  assert.equal(NOT_ASSIGNED, '');
  // „Nicht belegt“ lässt sich nicht speichern, auch nicht mit Raum.
  assert.equal(canSaveChannel({ ...fresh, zone: '3' }, 'read'), false);
  assert.equal(draftChanged(fresh, undefined, 'read'), false);
  // Ein gespeicherter Wert wird nie überschrieben.
  assert.equal(channelDraft({ ...saved, kind: 'operating_mode' }, 'read').kind, 'operating_mode');
});

// -- Runde 3 (Karte 4214B981, B2): eine Regel, ein Name -------------------------------------

import {
  channelPayload,
  rangeLine,
  sourceFields,
  writeKindOptions,
} from '../src/lib/devices/channel-draft';
import type { ControllerProperty } from '../src/lib/devices/types';

function prop(over: Partial<ControllerProperty>): ControllerProperty {
  return {
    id: 1, name: 'remote_temperature', value_type: 'numeric', unit: '°C', min_value: '-10.0000',
    max_value: '60.0000', readable: false, writable: true, values: [], last_value: null,
    last_value_at: null, last_value_age_seconds: null, label: 'Anzeige: Temperatur', display_label: null, write_kinds: [],
    write_hint: null, range_text: null, ...over,
  };
}

test('der Wertebereich kommt als Text vom Server, nie als vierstellige Grenze oder „enum“', () => {
  assert.equal(rangeLine(prop({ range_text: '5 bis 95 %', min_value: '5.0000', max_value: '95.0000' })), '5 bis 95 %');
  assert.equal(rangeLine(prop({ value_type: 'enum', values: ['enable', 'disable'], min_value: null, max_value: null })), 'enable, disable');
  assert.equal(rangeLine(prop({ value_type: 'enum', min_value: null, max_value: null })), null);
  assert.equal(rangeLine(prop({ range_text: null })), null);
});

test('die Quellen-Auswahl kommt aus write_kinds des Servers', () => {
  const options = writeKindOptions(prop({ write_kinds: ['fixed'] }), undefined);
  assert.deepEqual(options, [{ code: 'fixed', allowed: true }]);
});

test('die Temperatur-Anzeige zeigt Messwert vor Zonenwerten, nicht alphabetisch', () => {
  const options = writeKindOptions(prop({ write_kinds: ['sensor_temperature', 'zone_setpoint', 'zone_temperature'] }), undefined);
  assert.deepEqual(options.map((o) => o.code), ['sensor_temperature', 'zone_temperature', 'zone_setpoint']);
});

test('ein gespeicherter Kanal mit nicht mehr erlaubter Art bleibt sichtbar, als nicht erlaubt markiert', () => {
  const channel: ControllerChannel = { ...saved, property_name: 'comfort_temperature_min', kind: 'sensor_temperature' };
  const options = writeKindOptions(prop({ name: 'comfort_temperature_min', write_kinds: ['fixed'] }), channel);
  assert.deepEqual(options, [
    { code: 'fixed', allowed: true },
    { code: 'sensor_temperature', allowed: false },
  ]);
  // Ohne neue Wahl lässt sich die alte Art nicht erneut speichern -- der Server lehnte sie ab.
  const draft = channelDraft(channel, 'write');
  assert.equal(canSaveChannel(draft, 'write', ['fixed'], 'number'), false);
  draft.kind = 'fixed';
  draft.number = '18';
  assert.equal(canSaveChannel(draft, 'write', ['fixed'], 'number'), true);
});

test('nur die Felder der gewählten Quelle erscheinen', () => {
  assert.deepEqual(sourceFields(''), { zone: false, source: false, fixed: false });
  assert.deepEqual(sourceFields('sensor_temperature'), { zone: false, source: true, fixed: false });
  assert.deepEqual(sourceFields('sensor_humidity'), { zone: false, source: true, fixed: false });
  assert.deepEqual(sourceFields('zone_temperature'), { zone: true, source: false, fixed: false });
  assert.deepEqual(sourceFields('zone_setpoint'), { zone: true, source: false, fixed: false });
  assert.deepEqual(sourceFields('fixed'), { zone: false, source: false, fixed: true });
});

test('gespeichert wird nur, was zur gewählten Quelle gehört -- ausgeblendete Reste fallen weg', () => {
  const draft = { kind: 'fixed', zone: '3', source: '7', text: ' Bad ', number: ' 19,5 ' };
  assert.deepEqual(channelPayload(draft, 'write'), {
    kind: 'fixed', zone_id: null, source_device_id: null, fixed_text: 'Bad', fixed_number: '19,5',
  });
  assert.deepEqual(channelPayload({ ...draft, kind: 'sensor_humidity' }, 'write'), {
    kind: 'sensor_humidity', zone_id: null, source_device_id: 7, fixed_text: null, fixed_number: null,
  });
  assert.deepEqual(channelPayload({ ...draft, kind: 'zone_setpoint' }, 'write'), {
    kind: 'zone_setpoint', zone_id: 3, source_device_id: null, fixed_text: null, fixed_number: null,
  });
  assert.deepEqual(channelPayload({ ...draft, kind: 'zone_setpoint' }, 'read'), {
    kind: 'zone_setpoint', zone_id: 3, source_device_id: null, fixed_text: null, fixed_number: null,
  });
});

// -- Runde 3, Nachbesserung: fester Wert passend zum Feld, Hinweis nur, wo eine Wahl hilft -------

import { fixedInput, staleKindHint, NOT_ALLOWED_ANY_MORE } from '../src/lib/devices/channel-draft';

test('ein fester Wert fragt nur, was das Feld annimmt: Zahl, Auswahl oder Text', () => {
  assert.equal(fixedInput(prop({ value_type: 'numeric' })), 'number');
  assert.equal(fixedInput(prop({ value_type: 'enum', values: ['enable', 'disable'] })), 'choice');
  assert.equal(fixedInput(prop({ value_type: 'text' })), 'text');
  assert.equal(fixedInput(prop({ value_type: 'binary' })), 'text');
  assert.equal(fixedInput(prop({ value_type: 'enum' })), 'text');
  // Unbekannte Wertart: wie bisher beide Eingaben.
  assert.equal(fixedInput(prop({ value_type: 'composite' })), 'both');
});

test('gespeichert wird nur die Eingabe, die das Feld zeigt', () => {
  const draft = { kind: 'fixed', zone: '', source: '', text: 'alt', number: '19,5' };
  assert.deepEqual(channelPayload(draft, 'write', 'number'), {
    kind: 'fixed', zone_id: null, source_device_id: null, fixed_text: null, fixed_number: '19,5',
  });
  assert.deepEqual(channelPayload({ ...draft, text: 'enable' }, 'write', 'choice'), {
    kind: 'fixed', zone_id: null, source_device_id: null, fixed_text: 'enable', fixed_number: null,
  });
  assert.deepEqual(channelPayload(draft, 'write', 'text'), {
    kind: 'fixed', zone_id: null, source_device_id: null, fixed_text: 'alt', fixed_number: null,
  });
  assert.deepEqual(channelPayload(draft, 'write', 'both'), {
    kind: 'fixed', zone_id: null, source_device_id: null, fixed_text: 'alt', fixed_number: '19,5',
  });
});

test('„nicht mehr erlaubt“ nur, wo eine andere Quelle wählbar ist; sonst sagt write_hint, warum', () => {
  const channel: ControllerChannel = { ...saved, property_name: 'comfort_temperature_min', kind: 'sensor_temperature' };
  assert.equal(staleKindHint(prop({ write_kinds: ['fixed'] }), channel), NOT_ALLOWED_ANY_MORE);
  // Gerät ist irgendwo Aktor: nichts ist wählbar, der Hinweis „bis Sie … wählen“ führte ins Leere.
  assert.equal(staleKindHint(prop({ write_kinds: [], write_hint: 'Erst nirgends Aktor …' }), channel), null);
  assert.equal(staleKindHint(prop({ write_kinds: ['sensor_temperature'] }), channel), null);
  assert.equal(staleKindHint(prop({ write_kinds: ['fixed'] }), undefined), null);
});

test('abweichende Eingaben gelten als nicht gespeichert, der Serverstand nicht', () => {
  assert.equal(draftChanged(channelDraft(saved, 'write'), saved, 'write'), false);
  assert.equal(draftChanged(channelDraft(undefined, 'write'), undefined, 'write'), false);
  assert.equal(draftChanged({ ...channelDraft(undefined, 'write'), kind: 'fixed' }, undefined, 'write'), true);
  assert.equal(draftChanged({ ...channelDraft(saved, 'write'), source: '8' }, saved, 'write'), true);
});

test('eine gespeicherte Zahl steht ohne angehängte Nullen im Formular', () => {
  const number = (fixed_number: string) => channelDraft({ ...saved, kind: 'fixed', fixed_number }, 'write').number;
  assert.equal(number('21.0000'), '21');
  assert.equal(number('21.5000'), '21.5');
  assert.equal(number('100'), '100');
});

// -- Merge mit Karte 1EBA8B21: der Grund steht einmal ----------------------------------------

import { noteBeyondStatus } from '../src/lib/devices/channel-draft';

test('der Hinweis am Kanal wiederholt die Standzeile nicht, nur was darüber hinausgeht', () => {
  const status = { state: 'not_sent' as const, text: 'Nicht gesendet: Grund.' };
  const at = (note: string | null, display_state: ControllerChannel['display_state']) =>
    noteBeyondStatus({ ...saved, note, display_state });
  assert.equal(at('Nicht gesendet: Grund.', status), null);
  assert.equal(at('Nicht gesendet: Grund. Nächster Schritt.', status), 'Nächster Schritt.');
  assert.equal(at('Etwas anderes.', status), 'Etwas anderes.');
  assert.equal(at('Nicht gesendet: Grund.', { state: 'pending', text: 'Nicht gesendet: Grund.' }), 'Nicht gesendet: Grund.');
  assert.equal(at('Hinweis.', null), 'Hinweis.');
  assert.equal(at(null, status), null);
});

// -- Runde 4 (Karte 4214B981, B4): der Feldtitel ohne englischen Rohtyp ------------------------


// -- Runde 4 (Karte 4214B981, B5): ohne festen Wert kein Speichern ----------------------------


test('„Fester Wert“ ohne Zahl: Speichern gesperrt, ein Hinweis sagt, was fehlt', () => {
  const draft = channelDraft(undefined, 'write');
  draft.kind = 'fixed';
  assert.equal(canSaveChannel(draft, 'write', ['fixed'], 'number'), false);
  assert.equal(fixedValueMissing(draft, 'number'), 'Trage eine feste Zahl ein, dann lässt sich speichern.');
  draft.number = '   ';
  assert.equal(canSaveChannel(draft, 'write', ['fixed'], 'number'), false);
  draft.number = '18';
  assert.equal(canSaveChannel(draft, 'write', ['fixed'], 'number'), true);
  assert.equal(fixedValueMissing(draft, 'number'), null);
});

test('dasselbe für Text und Auswahl -- für jedes Feld mit fester Quelle, nicht nur ein Gerät', () => {
  const draft = channelDraft(undefined, 'write');
  draft.kind = 'fixed';
  assert.equal(canSaveChannel(draft, 'write', undefined, 'text'), false);
  assert.equal(fixedValueMissing(draft, 'text'), 'Trage einen festen Text ein, dann lässt sich speichern.');
  assert.equal(canSaveChannel(draft, 'write', undefined, 'choice'), false);
  assert.equal(fixedValueMissing(draft, 'choice'), 'Wähle einen festen Wert, dann lässt sich speichern.');
  // Unbekannte Wertart: Der Server nimmt dort den Text (`fixed_text`), eine Zahl allein genügt nicht.
  draft.number = '3';
  assert.equal(canSaveChannel(draft, 'write', undefined, 'both'), false);
  draft.text = 'an';
  assert.equal(canSaveChannel(draft, 'write', undefined, 'text'), true);
  assert.equal(canSaveChannel(draft, 'write', undefined, 'choice'), true);
  assert.equal(canSaveChannel(draft, 'write', undefined, 'both'), true);
});

test('ohne „Fester Wert“ fehlt kein fester Wert', () => {
  const draft = channelDraft(saved, 'write');
  assert.equal(fixedValueMissing(draft, 'number'), null);
  assert.equal(canSaveChannel(draft, 'write', ['sensor_humidity'], 'number'), true);
});

// -- Gegenlesen R4 (Karte 4214B981): Grenzfälle ------------------------------------------------

function fixedDraft(over: Partial<ChannelDraft>): ChannelDraft {
  return { ...channelDraft(undefined, 'write'), kind: 'fixed', ...over };
}

test('„0“ ist ein Wert und sperrt Speichern nicht', () => {
  assert.equal(fixedValueMissing(fixedDraft({ number: '0' }), 'number'), null);
  assert.equal(canSaveChannel(fixedDraft({ number: '0' }), 'write', ['fixed'], 'number'), true);
  assert.equal(fixedValueMissing(fixedDraft({ text: '0' }), 'text'), null);
});

test('ein Text nur aus Leerzeichen zählt als leer, auch bei der Auswahl', () => {
  assert.notEqual(fixedValueMissing(fixedDraft({ text: '   ' }), 'text'), null);
  assert.equal(canSaveChannel(fixedDraft({ text: ' \t' }), 'write', ['fixed'], 'text'), false);
  assert.notEqual(fixedValueMissing(fixedDraft({ number: '  ' }), 'number'), null);
});

test('bei einer Auswahl sperrt nur „Bitte wählen“ (leer), nicht eine gewählte Auswahl', () => {
  assert.equal(canSaveChannel(fixedDraft({ text: '' }), 'write', ['fixed'], 'choice'), false);
  assert.equal(fixedValueMissing(fixedDraft({ text: '' }), 'choice'), 'Wähle einen festen Wert, dann lässt sich speichern.');
  assert.equal(canSaveChannel(fixedDraft({ text: 'enable' }), 'write', ['fixed'], 'choice'), true);
  assert.equal(fixedValueMissing(fixedDraft({ text: 'enable' }), 'choice'), null);
});


test('„Nicht belegt“ bei gespeichertem Kanal entfernt ihn; gesperrtes Speichern nennt den Grund (Abnahme B3)', async () => {
  const { readSave } = await import('../src/lib/devices/channel-draft');
  const stored = { ...saved, kind: 'zone_setpoint', zone_id: 3, removable: true };
  const cleared = { ...channelDraft(stored, 'read'), kind: NOT_ASSIGNED };
  assert.deepEqual(readSave(cleared, stored), {
    action: 'remove', hint: '„Speichern“ entfernt die gespeicherte Belegung. Du wirst vorher gefragt.',
  });
  assert.deepEqual(readSave(cleared, { ...stored, removable: false }), {
    action: null, hint: 'Die Belegung entfernen darfst du hier nicht. Wähle eine Verwendung, um sie zu ändern.',
  });
  const fresh = channelDraft(undefined, 'read');
  assert.deepEqual(readSave(fresh, undefined), { action: null, hint: null });
  assert.equal(readSave({ ...fresh, zone: '3' }, undefined).hint, 'Wähle eine Verwendung, dann lässt sich speichern.');
  assert.equal(readSave({ ...fresh, kind: 'operating_mode' }, undefined).hint, 'Wähle einen Raum, dann lässt sich speichern.');
  assert.deepEqual(readSave({ ...fresh, kind: 'operating_mode', zone: '3' }, undefined), { action: 'save', hint: null });
  assert.deepEqual(readSave(channelDraft(stored, 'read'), stored), { action: null, hint: null });
});
