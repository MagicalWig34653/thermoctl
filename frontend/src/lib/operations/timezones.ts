// Time zones by the names people know. The stored value stays the IANA name.

const COMMON: readonly [string, string][] = [
  ['Europe/Berlin', 'Deutschland (Berlin)'],
  ['Europe/Vienna', 'Österreich (Wien)'],
  ['Europe/Zurich', 'Schweiz (Zürich)'],
  ['Europe/Amsterdam', 'Niederlande (Amsterdam)'],
  ['Europe/Brussels', 'Belgien (Brüssel)'],
  ['Europe/Luxembourg', 'Luxemburg'],
  ['Europe/Paris', 'Frankreich (Paris)'],
  ['Europe/Rome', 'Italien (Rom)'],
  ['Europe/Madrid', 'Spanien (Madrid)'],
  ['Europe/Lisbon', 'Portugal (Lissabon)'],
  ['Europe/London', 'Großbritannien (London)'],
  ['Europe/Dublin', 'Irland (Dublin)'],
  ['Europe/Copenhagen', 'Dänemark (Kopenhagen)'],
  ['Europe/Oslo', 'Norwegen (Oslo)'],
  ['Europe/Stockholm', 'Schweden (Stockholm)'],
  ['Europe/Helsinki', 'Finnland (Helsinki)'],
  ['Europe/Warsaw', 'Polen (Warschau)'],
  ['Europe/Prague', 'Tschechien (Prag)'],
  ['Europe/Budapest', 'Ungarn (Budapest)'],
  ['Europe/Athens', 'Griechenland (Athen)'],
  ['Europe/Istanbul', 'Türkei (Istanbul)'],
  ['UTC', 'Weltzeit (UTC)'],
];

export interface ZoneOption {
  value: string;
  label: string;
}

/** The familiar zones first, then every other zone the browser knows. A stored zone that is in
 *  neither list is offered as it is: opening the page must never change it. */
export function timeZoneOptions(
  current: string,
  all: readonly string[] = Intl.supportedValuesOf('timeZone'),
): { common: ZoneOption[]; other: ZoneOption[] } {
  const common = COMMON.map(([value, label]) => ({ value, label }));
  const known = new Set(common.map((o) => o.value));
  const rest = new Set(all.filter((z) => !known.has(z)));
  if (current && !known.has(current)) rest.add(current);
  return { common, other: [...rest].sort().map((value) => ({ value, label: value.replaceAll('_', ' ') })) };
}
