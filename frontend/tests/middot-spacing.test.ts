// F7 (UX-Prüfung 16.12.), Art wie U8/U12: Svelte streicht das Leerzeichen am Anfang eines Blocks
// oder Elements, aus „S1 · Zigbee2MQTT“ wird „S1· Zigbee2MQTT“. Richtig ist `{' '}·`.
import assert from 'node:assert/strict';
import { readdirSync, readFileSync } from 'node:fs';
import { join } from 'node:path';
import { test } from 'node:test';
import { fileURLToPath } from 'node:url';
import { parse } from 'svelte/compiler';

const SRC = fileURLToPath(new URL('../src/', import.meta.url));

function verschluckt(node: unknown, found: number[]): void {
  if (Array.isArray(node)) {
    for (const child of node) verschluckt(child, found);
    return;
  }
  if (node === null || typeof node !== 'object') return;
  const n = node as { type?: string; nodes?: { type: string; data?: string; start: number }[] };
  const first = n.type === 'Fragment' ? n.nodes?.[0] : undefined;
  if (first?.type === 'Text' && /^\s+·/.test(first.data ?? '')) found.push(first.start);
  for (const value of Object.values(node)) verschluckt(value, found);
}

test('kein Mittelpunkt verliert sein Leerzeichen am Anfang eines Blocks oder Elements', () => {
  const stellen: string[] = [];
  for (const file of readdirSync(SRC, { recursive: true, encoding: 'utf8' })) {
    if (!file.endsWith('.svelte')) continue;
    const source = readFileSync(join(SRC, file), 'utf8');
    const found: number[] = [];
    verschluckt(parse(source, { modern: true }).fragment, found);
    for (const start of found) stellen.push(`${file}:${source.slice(0, start).split('\n').length}`);
  }
  assert.deepEqual(stellen, []);
});
