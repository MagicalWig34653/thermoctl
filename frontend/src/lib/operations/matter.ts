// Reine Logik des Matter-Abschnitts auf „Verbindungen“ (Karte 9B82F340): Beschriftungen, Code- und
// Countdown-Format, QR-Matrix. Die Bridge schaltet keine Heizung; was sie in Apple Home zeigt,
// steuert thermoctl über MQTT. Ein- und ausgeschaltet wird sie nur über die Startoption.
import { encode } from 'uqr';
import type { Failure } from '../rooms/logic';
import type { MatterEntity, MatterFabric, MatterState, MatterStatus } from './types';

export type MatterTone = 'ok' | 'neutral' | 'warn' | 'error';

const STATE_LABELS: Record<MatterState, { text: string; tone: MatterTone }> = {
  running: { text: 'Läuft', tone: 'ok' },
  starting: { text: 'Startet', tone: 'neutral' },
  stopped: { text: 'Gestoppt', tone: 'warn' },
  error: { text: 'Fehler', tone: 'error' },
  off: { text: 'Ausgeschaltet', tone: 'neutral' },
};

export function matterStateLabel(state: MatterState): { text: string; tone: MatterTone } {
  return STATE_LABELS[state] ?? { text: String(state), tone: 'warn' };
}

export const UNKNOWN_SYSTEM = 'Unbekanntes System';

export function fabricTitle(fabric: MatterFabric): string {
  return fabric.vendor_name?.trim() || UNKNOWN_SYSTEM;
}

/** Die vom Controller gesetzte Bezeichnung, falls es eine gibt. */
export function fabricLabel(fabric: MatterFabric): string | null {
  return fabric.label.trim() || null;
}

/** Manueller Kopplungscode zum Abtippen: 11 Ziffern als 4-3-4, 21 Ziffern als 4-3-4-5-5. */
export function formatPairingCode(code: string): string {
  const digits = code.replace(/[\s-]/g, '');
  if (!/^\d+$/.test(digits)) return code;
  if (digits.length === 11) return `${digits.slice(0, 4)}-${digits.slice(4, 7)}-${digits.slice(7)}`;
  if (digits.length === 21) {
    return [digits.slice(0, 4), digits.slice(4, 7), digits.slice(7, 11), digits.slice(11, 16), digits.slice(16)].join('-');
  }
  return code;
}

/** Restzeit bis `expiresAt` in ganzen Sekunden (aufgerundet, nie negativ); null ohne Ablauf. */
export function remainingSeconds(expiresAt: string | null, nowMs: number): number | null {
  if (expiresAt === null) return null;
  const end = new Date(expiresAt).getTime();
  if (Number.isNaN(end)) return null;
  return Math.max(0, Math.ceil((end - nowMs) / 1000));
}

export function countdownText(expiresAt: string | null, nowMs: number): string | null {
  const left = remainingSeconds(expiresAt, nowMs);
  if (left === null) return null;
  if (left === 0) return 'abgelaufen';
  const minutes = Math.floor(left / 60);
  const seconds = String(left % 60).padStart(2, '0');
  return `noch ${minutes}:${seconds} min`;
}

/** Ruhezone in Modulen; der Standard verlangt vier. */
export const QR_QUIET_ZONE = 4;

/** QR-Code als SVG-Pfad: ein Einheitsquadrat je dunklem Modul, Ruhezone eingeschlossen. Das Bild
 *  wird in der Seite selbst gezeichnet (kein `{@html}`), die Farben setzt die Komponente fest auf
 *  Schwarz auf Weiß -- auch im Dunkelmodus, sonst scannt die Home-App nicht zuverlässig. */
export function qrModules(payload: string): { size: number; path: string } {
  const qr = encode(payload, { ecc: 'M', border: QR_QUIET_ZONE });
  let path = '';
  qr.data.forEach((row, y) => {
    row.forEach((dark, x) => {
      if (dark) path += `M${x} ${y}h1v1h-1z`;
    });
  });
  return { size: qr.size, path };
}

/** Wie man die Bridge einschaltet -- abhängig davon, ob thermoctl als Add-on läuft. */
export function enableInstructions(addon: boolean): string {
  return addon
    ? 'In Home Assistant unter Einstellungen → Add-ons → thermoctl → Konfiguration die Option matter_bridge einschalten, speichern und das Add-on neu starten.'
    : 'Den Container mit der Umgebungsvariable THERMOCTL_MATTER_BRIDGE=on starten (Compose-Datei oder docker run -e) und neu starten. Dafür ist das Host-Netz nötig.';
}

const ENTITY_KINDS: Record<string, string> = {
  thermostat: 'Thermostat (Aus/Heizen)',
};

export function matterEntityKind(kind: string): string {
  return ENTITY_KINDS[kind] ?? kind;
}

/** Was in Apple Home erscheint: die Liste der API, falls geliefert, sonst je Zone ein Thermostat. */
export function matterEntities(status: Pick<MatterStatus, 'zones' | 'entities'>): MatterEntity[] {
  if (status.entities) return status.entities;
  return status.zones.map((zone) => ({ zone_id: zone.id, kind: 'thermostat', name: zone.name }));
}

const ACTION_ERRORS: Record<string, string> = {
  bridge_unreachable: 'Die Matter-Bridge ist gerade nicht erreichbar. Status neu laden und es erneut versuchen; startet sie nicht, steht der Grund im Log.',
  unknown_fabric: 'Diese Kopplung gibt es nicht mehr. Die Liste wurde neu geladen.',
  reset_failed: 'Die Bridge konnte die Kopplungen nicht zurücksetzen. Den Dienst neu starten und es erneut versuchen.',
};

/** Fehlertext für eine Matter-Aktion: bekannte Codes des Vertrags als Satz, sonst der Servertext. */
export function matterActionError(failure: Failure): string {
  return (failure.code !== null ? ACTION_ERRORS[failure.code] : undefined) ?? failure.message;
}
