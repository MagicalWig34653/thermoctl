// Entwurf eines Kanals auf der Seite „Bediengeräte“: was das Formular vorbelegt und wann es
// gespeichert werden darf.
import type { ControllerChannel } from './types';

export const READ_KINDS = ['zone_setpoint', 'operating_mode'];
export const WRITE_KINDS = ['sensor_temperature', 'sensor_humidity', 'zone_temperature', 'zone_setpoint', 'fixed'];

export type ChannelDraft = { kind: string; zone: string; source: string; text: string; number: string };

/** Vorbelegung aus dem gespeicherten Kanal. Ein unbelegtes Schreibfeld bleibt leer („Nicht
 * belegt“): Eine vorgewählte Quelle sähe aus wie eine Belegung, die es nicht gibt, und ein
 * Klick auf Speichern legte sie an. */
export function channelDraft(c: ControllerChannel | undefined, dir: 'read' | 'write'): ChannelDraft {
  return {
    kind: c?.kind ?? (dir === 'read' ? READ_KINDS[0] : ''),
    zone: c?.zone_id != null ? String(c.zone_id) : '',
    source: c?.source_device_id != null ? String(c.source_device_id) : '',
    text: c?.fixed_text ?? '',
    number: c?.fixed_number ?? '',
  };
}

/** Lesend braucht es einen Raum, schreibend eine gewählte Quelle. */
export function canSaveChannel(d: ChannelDraft, dir: 'read' | 'write'): boolean {
  return dir === 'read' ? d.zone !== '' : d.kind !== '';
}
