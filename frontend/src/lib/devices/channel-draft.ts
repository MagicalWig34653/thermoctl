// Entwurf eines Kanals auf der Seite „Bediengeräte“: was das Formular vorbelegt, welche Felder
// es zeigt und wann es gespeichert werden darf. Welche Quelle an welches Feld darf, entscheidet
// der Server (`write_kinds` je Merkmal, dieselbe Regel wie die Gerätekarte) -- hier steht keine
// eigene Liste der Schreib-Kanalarten mehr.
import type { ControllerChannel, ControllerProperty } from './types';

export const READ_KINDS = ['zone_setpoint', 'operating_mode'];
/** Auswahlwert „Nicht belegt“: Vorbelegung, wo nichts gespeichert ist (nie eine Art, die wie eine
 * Belegung aussähe). Speichern bleibt gesperrt, bis eine echte Verwendung gewählt ist. */
export const NOT_ASSIGNED = '';

export type ChannelDraft = { kind: string; zone: string; source: string; text: string; number: string };

/** Vorbelegung aus dem gespeicherten Kanal. Ein unbelegtes Schreibfeld bleibt leer („Nicht
 * belegt“): Eine vorgewählte Quelle sähe aus wie eine Belegung, die es nicht gibt, und ein
 * Klick auf Speichern legte sie an. */
export function channelDraft(c: ControllerChannel | undefined, dir: 'read' | 'write'): ChannelDraft {
  return {
    kind: c?.kind ?? NOT_ASSIGNED,
    zone: c?.zone_id != null ? String(c.zone_id) : '',
    source: c?.source_device_id != null ? String(c.source_device_id) : '',
    text: c?.fixed_text ?? '',
    // Die Datenbank liefert „21.0000“; gezeigt wird, was man eingibt.
    number: (c?.fixed_number ?? '').replace(/(\.\d*?)0+$/, '$1').replace(/\.$/, ''),
  };
}

/** Lesend braucht es einen Raum, schreibend eine gewählte Quelle -- und, wenn der Server die
 * erlaubten Arten nennt, eine davon (eine nicht mehr erlaubte gespeicherte lehnte er ab). Bei
 * „Fester Wert“ auch den Wert selbst (`fixedValueMissing`, mit der Eingabe des Felds `fixed`). */
export function canSaveChannel(d: ChannelDraft, dir: 'read'): boolean;
export function canSaveChannel(
  d: ChannelDraft,
  dir: 'write',
  allowed: readonly string[] | undefined,
  fixed: FixedInput,
): boolean;
export function canSaveChannel(
  d: ChannelDraft,
  dir: 'read' | 'write',
  allowed?: readonly string[],
  fixed?: FixedInput,
): boolean {
  if (dir === 'read') return d.kind !== NOT_ASSIGNED && d.zone !== '';
  // Beim Schreiben ist `fixed` Pflicht (Überladung oben): Ein Aufruf ohne die Eingabeart des
  // Felds könnte die Prüfung des festen Werts sonst stillschweigend überspringen.
  if (fixedValueMissing(d, fixed ?? 'both') !== null) return false;
  return d.kind !== '' && (allowed === undefined || allowed.includes(d.kind));
}

/** Was bei „Fester Wert“ noch fehlt, als Hinweis; null, wenn nichts fehlt oder die Quelle eine
 * andere ist. Dieselbe Regel wie der Server (`configure_channel`): ein Zahlenfeld braucht die
 * Zahl, jedes andere den Text -- auch bei unbekannter Wertart. Nur Bedienhilfe; abgelehnt wird
 * weiterhin dort. Leerzeichen zählen nicht (`channelPayload` schickt sie als null). */
export function fixedValueMissing(d: ChannelDraft, fixed: FixedInput): string | null {
  if (d.kind !== 'fixed') return null;
  if (fixed === 'number') return d.number.trim() ? null : 'Trage eine feste Zahl ein, dann lässt sich speichern.';
  if (d.text.trim()) return null;
  return fixed === 'choice'
    ? 'Wähle einen festen Wert, dann lässt sich speichern.'
    : 'Trage einen festen Text ein, dann lässt sich speichern.';
}

const ZONE_KINDS = new Set(['zone_temperature', 'zone_setpoint', 'operating_mode']);
const SOURCE_KINDS = new Set(['sensor_temperature', 'sensor_humidity']);

/** Welche Eingabefelder zur gewählten Quelle gehören: Raum nur bei Zonenwerten, Quellgerät nur
 * bei Messwerten eines Geräts, Fester Text/Feste Zahl nur bei „Fester Wert“. */
export function sourceFields(kind: string): { zone: boolean; source: boolean; fixed: boolean } {
  return { zone: ZONE_KINDS.has(kind), source: SOURCE_KINDS.has(kind), fixed: kind === 'fixed' };
}

/** Welche Eingabe ein fester Wert bekommt: ein Zahlenfeld nur „Feste Zahl“, ein Feld mit
 * Auswahlwerten die Auswahl, ein Text- oder Schaltfeld nur „Fester Text“ (der Server speichert dort
 * den Text). Nur bei einer unbekannten Wertart beide Eingaben wie bisher. */
export type FixedInput = 'number' | 'choice' | 'text' | 'both';

export function fixedInput(p: ControllerProperty): FixedInput {
  if (p.value_type === 'numeric') return 'number';
  if (p.values.length) return 'choice';
  if (['text', 'binary', 'enum'].includes(p.value_type)) return 'text';
  return 'both';
}

/** Was gespeichert wird: nur die Felder der gewählten Quelle, beim festen Wert nur die gezeigte
 * Eingabe. Ausgeblendete Reste (etwa ein Raum aus einer früheren Wahl) gehen nicht mit. */
export function channelPayload(d: ChannelDraft, dir: 'read' | 'write', fixed: FixedInput = 'both') {
  const show = dir === 'read' ? { zone: true, source: false, fixed: false } : sourceFields(d.kind);
  const text = show.fixed && fixed !== 'number';
  const number = show.fixed && (fixed === 'number' || fixed === 'both');
  return {
    kind: d.kind,
    zone_id: show.zone && d.zone ? Number(d.zone) : null,
    source_device_id: show.source && d.source ? Number(d.source) : null,
    fixed_text: text && d.text.trim() ? d.text.trim() : null,
    fixed_number: number && d.number.trim() ? d.number.trim() : null,
  };
}

/** Was das Feld annimmt, in Worten: die Auswahlwerte oder der Bereich des Servers („5 bis 95 %“);
 * sonst nichts -- nie der technische Typ („enum“) oder vierstellige Grenzen. */
export function rangeLine(p: ControllerProperty): string | null {
  if (p.values.length) return p.values.join(', ');
  return p.range_text;
}

/** Nur Reihenfolge der Anzeige, keine Regel: Welche Arten erlaubt sind, sagt `write_kinds`. */
const SHOW_ORDER = ['sensor_temperature', 'sensor_humidity', 'zone_temperature', 'zone_setpoint', 'fixed'];

/** Angebot der Quellen-Auswahl: die erlaubten Arten des Servers; eine gespeicherte, nicht mehr
 * erlaubte Art bleibt sichtbar (sonst zeigte die Auswahl etwas anderes, als gespeichert ist). */
export function writeKindOptions(
  p: ControllerProperty,
  saved: ControllerChannel | undefined,
): { code: string; allowed: boolean }[] {
  // Der Server liefert alphabetisch; gezeigt wird in fester Reihenfolge (Messwert, Zone, fest).
  const rank = (code: string) => (SHOW_ORDER.includes(code) ? SHOW_ORDER.indexOf(code) : SHOW_ORDER.length);
  const options = [...p.write_kinds].sort((a, b) => rank(a) - rank(b)).map((code) => ({ code, allowed: true }));
  if (saved && !p.write_kinds.includes(saved.kind)) options.push({ code: saved.kind, allowed: false });
  return options;
}

export const NOT_ALLOWED_ANY_MORE =
  'Diese Quelle ist hier nicht mehr erlaubt. Der gespeicherte Kanal bleibt bestehen, bis Sie eine erlaubte Quelle wählen und speichern.';

/** Hinweis zu einer gespeicherten, nicht mehr erlaubten Quelle -- nur, wo eine erlaubte wählbar
 * ist. Ist gar nichts erlaubt (das Gerät ist irgendwo Aktor), sagt `write_hint`, warum; „bis Sie
 * eine erlaubte Quelle wählen“ führte dort ins Leere. */
export function staleKindHint(p: ControllerProperty, saved: ControllerChannel | undefined): string | null {
  if (!saved || !p.write_kinds.length || p.write_kinds.includes(saved.kind)) return null;
  return NOT_ALLOWED_ANY_MORE;
}

/** Weicht das Formular vom gespeicherten Kanal ab? Dann ist das Gezeigte nicht gespeichert. */
export function draftChanged(d: ChannelDraft, c: ControllerChannel | undefined, dir: 'read' | 'write'): boolean {
  const stored = channelDraft(c, dir);
  return (Object.keys(stored) as (keyof ChannelDraft)[]).some((k) => d[k] !== stored[k]);
}

/** Der Hinweis am gespeicherten Kanal ohne das, was die Standzeile darüber schon sagt.
 *
 * Beide kommen aus `write_block` (Server): Die Standzeile nennt „Nicht gesendet: …“, der Hinweis
 * denselben Grund, manchmal mit nächstem Schritt. Der Grund steht einmal; null, wenn nichts bleibt.
 */
export function noteBeyondStatus(c: ControllerChannel): string | null {
  if (!c.note) return null;
  const status = c.display_state;
  if (status?.state !== 'not_sent' || !c.note.startsWith(status.text)) return c.note;
  return c.note.slice(status.text.length).trim() || null;
}

/** Was „Speichern“ bei „Was ankommt“ tut, und der Satz darunter: warum es gesperrt ist oder
 * dass es entfernt. „Nicht belegt“ an einem gespeicherten Kanal heißt: Belegung entfernen. */
export function readSave(
  d: ChannelDraft,
  c: ControllerChannel | undefined,
): { action: 'save' | 'remove' | null; hint: string | null } {
  if (!draftChanged(d, c, 'read')) return { action: null, hint: null };
  if (d.kind === NOT_ASSIGNED) {
    if (!c) return { action: null, hint: 'Wähle eine Verwendung, dann lässt sich speichern.' };
    return c.removable
      ? { action: 'remove', hint: '„Speichern“ entfernt die gespeicherte Belegung. Du wirst vorher gefragt.' }
      : { action: null, hint: 'Die Belegung entfernen darfst du hier nicht. Wähle eine Verwendung, um sie zu ändern.' };
  }
  if (!canSaveChannel(d, 'read')) return { action: null, hint: 'Wähle einen Raum, dann lässt sich speichern.' };
  return { action: 'save', hint: null };
}
