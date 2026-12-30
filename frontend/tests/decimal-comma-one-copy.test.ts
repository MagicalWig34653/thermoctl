// Card 30AFA9B2: the German decimal comma is written in one place, `lib/rooms/decimal.ts`.
import assert from 'node:assert/strict';
import { readdirSync, readFileSync } from 'node:fs';
import { join } from 'node:path';
import { test } from 'node:test';
import { fileURLToPath } from 'node:url';

import { decimalComma } from '../src/lib/rooms/decimal';

const SRC = fileURLToPath(new URL('../src/', import.meta.url));
// Turning a dot into a comma by hand: replace/replaceAll with a string or regex dot, or split/join.
const COPY = /(replace(All)?\(\s*(['"`]\.['"`]|\/\\\.\/g?)|split\(\s*['"`]\.['"`]\s*\)\s*\.join\()\s*,?\s*['"`]?,/g;

test('decimalComma keeps every digit and only swaps the dot', () => {
  assert.equal(decimalComma('0.50'), '0,50');
  assert.equal(decimalComma('-12.345'), '-12,345');
  assert.equal(decimalComma('21'), '21');
  assert.equal(decimalComma(''), '');
});

test('the pattern catches the usual spellings of a copy', () => {
  for (const copy of [`v.replace('.', ',')`, `v.replace(".", ",")`, `v.replaceAll('.', ',')`, `v.replace(/\\./g, ',')`, `v.split('.').join(',')`]) {
    assert.ok(copy.match(COPY), copy);
  }
});

test('no second copy of the decimal comma in frontend/src', () => {
  const found: string[] = [];
  for (const file of readdirSync(SRC, { recursive: true, encoding: 'utf8' })) {
    if (!/\.(ts|svelte)$/.test(file)) continue;
    const hits = readFileSync(join(SRC, file), 'utf8').match(COPY)?.length ?? 0;
    for (let i = 0; i < hits; i += 1) found.push(file);
  }
  assert.deepEqual(found, ['lib/rooms/decimal.ts']);
});
