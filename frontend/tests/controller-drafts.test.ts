import assert from 'node:assert/strict';
import { test } from 'node:test';
import { canSaveChannel, channelDraft } from '../src/lib/devices/channel-draft';
import type { ControllerChannel } from '../src/lib/devices/types';

const saved: ControllerChannel = {
  property_name: 'remote_humidity', direction: 'write', kind: 'sensor_humidity',
  zone_id: null, source_device_id: 7, fixed_text: null, fixed_number: null,
};

test('ein unbelegtes Feld steht auf „Nicht belegt“ statt auf einer vorgewählten Quelle', () => {
  const draft = channelDraft(undefined, 'write');
  assert.equal(draft.kind, '');
  assert.equal(canSaveChannel(draft, 'write'), false);
});

test('ein belegtes Feld zeigt seine Quelle und lässt sich speichern', () => {
  const draft = channelDraft(saved, 'write');
  assert.deepEqual(draft, { kind: 'sensor_humidity', zone: '', source: '7', text: '', number: '' });
  assert.equal(canSaveChannel(draft, 'write'), true);
});

test('erst eine gewählte Quelle macht Speichern möglich', () => {
  const draft = channelDraft(undefined, 'write');
  draft.kind = 'fixed';
  assert.equal(canSaveChannel(draft, 'write'), true);
});

test('was ankommt, braucht wie bisher einen Raum', () => {
  const draft = channelDraft(undefined, 'read');
  assert.equal(draft.kind, 'zone_setpoint');
  assert.equal(canSaveChannel(draft, 'read'), false);
  draft.zone = '3';
  assert.equal(canSaveChannel(draft, 'read'), true);
});
