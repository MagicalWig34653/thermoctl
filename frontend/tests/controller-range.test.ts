import assert from 'node:assert/strict';
import { test } from 'node:test';
import { plainNumber } from '../src/lib/devices/channel-draft';

test('Bediengeräte: die Schrittweite so, wie man sie eintippt', () => {
  assert.equal(plainNumber('0.50'), '0,5');
  assert.equal(plainNumber('1.00'), '1');
  assert.equal(plainNumber('10'), '10');
  assert.equal(plainNumber(null), '');
});
