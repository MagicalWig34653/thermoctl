// U25/U26 (Barrierefreiheit): Hilfe-Knöpfe stehen neben der Überschrift, nicht darin; gleichnamige
// Aktionen nennen ihr Ziel im zugänglichen Namen. Quelltext-Tests wie die übrigen Dateien hier.

import assert from 'node:assert/strict';
import { readFileSync, readdirSync, statSync } from 'node:fs';
import { test } from 'node:test';

const ROOT = new URL('../src/lib/components/', import.meta.url);

function svelteFiles(dir: URL, out: string[] = []): string[] {
  for (const name of readdirSync(dir)) {
    const url = new URL(name + (statSync(new URL(name, dir)).isDirectory() ? '/' : ''), dir);
    if (name.endsWith('.svelte')) out.push(url.pathname);
    else if (name.indexOf('.') < 0) svelteFiles(url, out);
  }
  return out;
}
const read = (rel: string) => readFileSync(new URL(rel, ROOT), 'utf8');

// U25: ein Hilfe-Knopf in <h1>…<h6> macht seinen Text („Hilfe zu …“) zum Teil der Überschrift.
test('U25: kein Hilfe-Knopf steht innerhalb einer Überschrift', () => {
  const offenders: string[] = [];
  for (const file of svelteFiles(ROOT)) {
    const text = readFileSync(file, 'utf8');
    for (const m of text.matchAll(/<h([1-6])\b[^>]*>([\s\S]*?)<\/h\1>/g)) {
      if (/<(OpsHelp|HelpTip)\b/.test(m[2])) offenders.push(`${file.split('/components/')[1]}: ${m[2].trim().slice(0, 40)}`);
    }
  }
  assert.deepEqual(offenders, []);
});

test('U25: die Hilfe-Knöpfe sind erhalten (neben der Überschrift)', () => {
  for (const [file, term] of [
    ['operations/FormCard.svelte', 'OpsHelp'],
    ['operations/FieldGroup.svelte', 'OpsHelp'],
    ['operations/StateCards.svelte', 'OpsHelp'],
    ['operations/ClusterPage.svelte', 'OpsHelp'],
    ['history/HeatingTime.svelte', 'HelpTip'],
    ['history/WearPage.svelte', 'HelpTip'],
    ['rooms/RoomView.svelte', 'HelpTip'],
  ] as const) assert.match(read(file), new RegExp(`<${term} term=`), file);
});

// U26: sichtbarer Text bleibt kurz, der Name nennt das Ziel (beginnt mit dem sichtbaren Text).
test('U26 Personen & Rechte: Vorschau, Passwort setzen, Sperren, Aktivieren nennen die Person', () => {
  const src = read('access/UsersPanel.svelte');
  for (const word of ['Vorschau', 'Passwort setzen', 'Sperren', 'Aktivieren']) {
    assert.match(src, new RegExp('aria-label=\\{`' + word + '[ :][^`]*\\$\\{[^`]*\\}`\\}'), word);
  }
  assert.match(src, /confirmAriaLabel=/);
});

test('U26 Personen & Rechte: Speichern im Token-Dialog nennt den Token', () => {
  assert.match(read('access/TokensPage.svelte'), /aria-label=\{`Speichern[ :][^`]*\$\{editTarget\?\.name[^`]*`\}/);
});

test('U26 Temperaturmodi: Speichern und Löschen nennen den Modus', () => {
  const src = read('schedule/ModesAdmin.svelte');
  assert.match(src, /aria-label=\{`Speichern: Modus \$\{mode\.name\}`\}/);
  assert.match(src, /aria-label=\{`Löschen: Modus \$\{mode\.name\}`\}/);
  assert.match(src, /aria-label=\{`Wirklich löschen: Modus \$\{mode\.name\}`\}/);
});

test('U26 Anlagenbild: „Zuordnung ändern“ nennt den Raum', () => {
  assert.match(read('devices/PlantPage.svelte'), /aria-label=\{`Zuordnung ändern: \$\{z\.name\}`\}/);
});
