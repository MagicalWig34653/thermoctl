import test from 'node:test';
import assert from 'node:assert/strict';
import { placeholderHeights, rememberHeights } from '../src/lib/operations/card-heights.ts';

function memory(initial: string | null = null) {
  let value = initial;
  return () => ({ getItem: () => value, setItem: (_: string, next: string) => void (value = next) });
}
const blocked = () => {
  throw new Error('SecurityError');
};

test('ohne Gemerktes gelten die Standardhöhen je Spaltenzahl', () => {
  assert.equal(placeholderHeights(390, memory())[0], 506);
  assert.equal(placeholderHeights(1280, memory())[0], 422);
});

test('Gemerktes gilt nur in derselben Fensterbreite', () => {
  const store = memory();
  rememberHeights(390, [600, 200], store);
  assert.deepEqual(placeholderHeights(390, store), [600, 200]);
  assert.equal(placeholderHeights(1280, store).length, 8);
});

test('gesperrter oder kaputter Speicher stört nicht', () => {
  assert.equal(placeholderHeights(390, blocked).length, 8);
  assert.equal(placeholderHeights(390, memory('{kaputt')).length, 8);
  assert.equal(placeholderHeights(390, memory('{"width":390,"heights":["x"]}')).length, 8);
  rememberHeights(390, [1], blocked);
});
