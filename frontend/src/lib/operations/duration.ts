// Durations are stored and sent in seconds; people read and type them in a unit of their choice.

import { decimalComma } from '../rooms/decimal';

export type DurationUnit = 'seconds' | 'minutes' | 'hours' | 'days';

export const DURATION_UNITS: readonly { unit: DurationUnit; factor: number; one: string; many: string }[] = [
  { unit: 'seconds', factor: 1, one: 'Sekunde', many: 'Sekunden' },
  { unit: 'minutes', factor: 60, one: 'Minute', many: 'Minuten' },
  { unit: 'hours', factor: 3600, one: 'Stunde', many: 'Stunden' },
  { unit: 'days', factor: 86400, one: 'Tag', many: 'Tage' },
];

const factorOf = (unit: DurationUnit) => DURATION_UNITS.find((u) => u.unit === unit)!.factor;
const numberOf = (text: string): number | null => {
  const clean = text.trim().replace(',', '.');
  return /^-?(\d+(\.\d*)?|\.\d+)$/.test(clean) ? Number(clean) : null;
};
const written = (value: number) => decimalComma(String(Math.round(value * 1e6) / 1e6));

/** The largest unit the duration divides into without a remainder. */
export function bestUnit(seconds: string): DurationUnit {
  const value = numberOf(seconds);
  if (!value) return 'seconds';
  return [...DURATION_UNITS].reverse().find((u) => value % u.factor === 0)?.unit ?? 'seconds';
}

export function toUnit(seconds: string, unit: DurationUnit): string {
  const value = numberOf(seconds);
  return value === null ? seconds : written(value / factorOf(unit));
}

/** Text that is no number goes through unchanged, so that the server names the problem. */
export function toSeconds(text: string, unit: DurationUnit): string {
  const value = numberOf(text);
  return value === null ? text : written(value * factorOf(unit));
}

export function formatDuration(seconds: string): string {
  const unit = DURATION_UNITS.find((u) => u.unit === bestUnit(seconds))!;
  const count = toUnit(seconds, unit.unit);
  return `${count} ${count === '1' ? unit.one : unit.many}`;
}

export const withoutSecondsSuffix = (label: string): string => label.replace(/\s*\(Sekunden\)$/, '');

export function outOfRange(seconds: string, minimum: string, maximum?: string): boolean {
  const value = numberOf(seconds);
  return value !== null && (value < Number(minimum) || (maximum !== undefined && value > Number(maximum)));
}
