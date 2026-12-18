// Aufrufe der Regelungs-, Betriebs- und Einstellungsschnittstelle. Schreibende Aufrufe laufen
// genau einmal: kein automatisches Wiederholen, keine Warteschlange. Ein zweiter Versuch nach
// unklarem Ausgang könnte eine Freigabe oder einen Regelparameter doppelt setzen.
import type { Api } from '../api';
import type {
  ArmedResult, Interfaces, MatterFunctions, MatterStatus, MerossAccount, MerossAccountBody, NotificationKey, NotificationTest, Operation, ParametersPatch,
  RoomParameters, Settings,
} from './types';

export interface ThresholdBody {
  values: Record<string, string>;
}

export interface SensorFailureBody {
  fixed_on_seconds: string;
  fixed_off_seconds: string;
  recovery_seconds: string;
  recovery_samples: string;
  warm_restart_hysteresis_k: string;
  emergency_setpoint_c: string;
  curve_points: { outdoor_c: string; on_seconds: number; off_seconds: number }[];
}

export function createOperationsClient(api: Api) {
  return {
    parameters: (zoneId: number) => api.get<RoomParameters>(`/ui-api/rooms/${zoneId}/parameters`),
    saveParameters: (zoneId: number, patch: ParametersPatch) =>
      api.put<RoomParameters>(`/ui-api/rooms/${zoneId}/parameters`, patch),
    operation: () => api.get<Operation>('/ui-api/operation'),
    setArmed: (armed: boolean, reason: string) =>
      api.put<ArmedResult>('/ui-api/operation/armed', { armed, reason }),
    settings: () => api.get<Settings>('/ui-api/settings'),
    saveDefaults: (values: Record<string, string>, timezone: string) =>
      api.put<Settings>('/ui-api/settings/defaults', { values, timezone }),
    saveSolar: (body: { enabled: boolean; latitude: string | null; longitude: string | null }) =>
      api.put<Settings>('/ui-api/settings/solar-location', body),
    saveWindowAlarm: (body: ThresholdBody) => api.put<Settings>('/ui-api/settings/window-alarm', body),
    saveWindowTempDrop: (body: ThresholdBody) => api.put<Settings>('/ui-api/settings/window-temp-drop', body),
    saveSensorFailure: (body: SensorFailureBody) => api.put<Settings>('/ui-api/settings/sensor-failure', body),
    saveOutdoorSource: (deviceId: number | null) =>
      api.put<Settings>('/ui-api/settings/outdoor-source', { device_id: deviceId }),
    saveNotifications: (body: Record<NotificationKey, boolean>) =>
      api.put<Settings>('/ui-api/settings/notifications', body),
    /** `url`/`token` weglassen = unverändert, `""` = löschen. */
    saveRecipient: (body: { url?: string; token?: string }) =>
      api.put<Settings>('/ui-api/settings/notifications/recipient', body),
    testNotification: () => api.post<NotificationTest>('/ui-api/settings/notifications/test'),
    meross: () => api.get<MerossAccount>('/ui-api/settings/meross'),
    /** Weggelassene Felder bleiben unverändert. */
    saveMeross: (body: MerossAccountBody) => api.put<MerossAccount>('/ui-api/settings/meross', body),
    deleteMeross: () => api.delete<MerossAccount>('/ui-api/settings/meross'),
    interfaces: () => api.get<Interfaces>('/ui-api/interfaces'),
    matter: () => api.get<MatterStatus>('/ui-api/matter'),
    /** Kopplungsfenster für ein weiteres System öffnen (`true`) oder vorzeitig schließen (`false`). */
    matterWindow: (open: boolean) => api.post<MatterStatus>('/ui-api/matter/window', { open }),
    removeMatterFabric: (index: number) =>
      api.post<MatterStatus>(`/ui-api/matter/fabrics/${index}/remove`, { confirm: true }),
    resetMatterPairing: () => api.post<MatterStatus>('/ui-api/matter/reset-pairing', { confirm: true }),
    matterFunctions: () => api.get<MatterFunctions>('/ui-api/matter/functions'),
    /** `zone_id` null: alle Räume bzw. Anlage; `enabled` null: eigenen Wert entfernen. */
    setMatterFunction: (code: string, zone_id: number | null, enabled: boolean | null) =>
      api.put<MatterFunctions>('/ui-api/matter/functions', { function: code, zone_id, enabled }),
  };
}

export type OperationsClient = ReturnType<typeof createOperationsClient>;
