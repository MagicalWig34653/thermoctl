// Pure helpers of the meters page (no Svelte): wording of values, times and choices.
import { decimalComma } from '../rooms/decimal';

export type Reception = 'good' | 'weak' | 'none';

const KINDS: Record<string, string> = { cold_water: 'Kaltwasser', hot_water: 'Warmwasser' };
export const kindLabel = (code: string): string => KINDS[code] ?? 'Zähler';

const CUBIC = new Intl.NumberFormat('de-DE', { minimumFractionDigits: 3, maximumFractionDigits: 3 });
export const readingText = (value: string): string => `${CUBIC.format(Number(value))} m³`;

/** A stored number as it may be typed back: decimal comma, no thousands separators. */
export const inputNumber = (value: string | null): string => (value === null ? '' : decimalComma(value));

const RELATIVE = new Intl.RelativeTimeFormat('de-DE', { numeric: 'always' });

export function ago(iso: string, now: Date): string {
  const seconds = Math.max(0, (now.getTime() - new Date(iso).getTime()) / 1000);
  if (seconds < 60) return 'gerade eben';
  if (seconds < 3600) return RELATIVE.format(-Math.floor(seconds / 60), 'minute');
  if (seconds < 86_400) return RELATIVE.format(-Math.floor(seconds / 3600), 'hour');
  return RELATIVE.format(-Math.floor(seconds / 86_400), 'day');
}

export function receptionLine(reception: Reception, last: string | null, now: Date): string {
  // Right after adopting or a restart nothing has arrived yet; that is not a fault.
  if (reception === 'none' && !last) return 'Noch kein neuer Wert';
  const word = { good: 'Empfang gut', weak: 'Empfang schwach', none: 'Kein Empfang' }[reception];
  return last ? `${word} · ${ago(last, now)}` : word;
}

export function lastReception(moments: readonly (string | null)[]): string | null {
  return moments.reduce<string | null>(
    (newest, m) => (m && (!newest || Date.parse(m) > Date.parse(newest)) ? m : newest),
    null,
  );
}

export function retentionLabel(days: number): string {
  if (days % 365 === 0) return days === 365 ? '1 Jahr' : `${days / 365} Jahre`;
  return `${days} Tage`;
}

/** The offered choices plus a stored value set elsewhere (REST, MCP), in order. */
export function withCurrent(choices: readonly number[], current: number): number[] {
  return [...new Set([...choices, current])].sort((a, b) => a - b);
}

export const MONTHS = [
  'Januar', 'Februar', 'März', 'April', 'Mai', 'Juni',
  'Juli', 'August', 'September', 'Oktober', 'November', 'Dezember',
];

/** The days a cutoff date can have in `month`; 29 February counts. */
export function cutoffDays(month: number): number[] {
  return Array.from({ length: new Date(2000, month, 0).getDate() }, (_, i) => i + 1);
}
