// A failed load must never claim that a change may be pending: every `load` function maps
// its error in read mode.
import assert from 'node:assert/strict';
import { readdirSync, readFileSync } from 'node:fs';
import { test } from 'node:test';

const root = new URL('../src/lib/', import.meta.url);

test('every load function maps errors in read mode', () => {
  const wrong: string[] = [];
  for (const name of readdirSync(root, { recursive: true }) as string[]) {
    if (!/\.(ts|svelte)$/.test(name)) continue;
    const source = readFileSync(new URL(name, root), 'utf8');
    for (const match of source.matchAll(/^( *)(?:async function load|async load)\([^\n]*\{\n([\s\S]*?)\n\1\}/gm)) {
      for (const call of match[2].matchAll(/\b(?:access|schedule|ops|device|to)Failure\(([^()]*)\)/g)) {
        if (!call[1].includes("'read'")) wrong.push(`${name}: ${call[0]}`);
      }
    }
  }
  assert.deepEqual(wrong, []);
});
