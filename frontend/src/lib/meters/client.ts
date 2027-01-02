// Calls of the meters page. Writes run exactly once and answer with the whole page.
import type { Api } from '../api';
import type { Reception } from './logic';

export interface MeterPoint {
  id: number;
  name: string;
  kind: string;
  zone_id: number | null;
  zone_name: string | null;
  removed: boolean;
  meter_number: string | null;
  reception: Reception;
  last_received_at: string | null;
  counter_went_down: boolean;
  /** False without the right to see consumption: then `reading` is always null. */
  values_visible: boolean;
  reading: string | null;
  flow_alert: boolean | null;
}

export interface FoundMeter {
  id: string;
  meter_number: string;
  kind: string;
  reception: Reception;
  received_at: string | null;
}

export interface MeterSettings {
  flow_alert_enabled: boolean;
  flow_alert_hours: number;
  cutoff_month: number;
  cutoff_day: number;
  reading_retention_days: number;
  day_retention_days: number;
}

export interface MetersPage {
  today: string;
  timezone: string;
  receiver: { state: 'never' | 'connected' | 'offline'; since: string | null };
  points: MeterPoint[];
  discovered: FoundMeter[];
  zones: { id: number; name: string }[];
  readers: string[];
  settings: MeterSettings;
}

export function createMetersClient(api: Api) {
  const base = '/ui-api/meters';
  const point = (id: number) => `${base}/points/${id}`;
  return {
    page: () => api.get<MetersPage>(base),
    adopt: (body: { discovered_id: string; name: string; zone_id: number | null; start_value: string | null }) =>
      api.post<MetersPage>(`${base}/adopt`, body),
    dismiss: (id: string) => api.post<MetersPage>(`${base}/discovered/${id}/dismiss`),
    update: (id: number, body: { name?: string; zone_id?: number | null }) => api.put<MetersPage>(point(id), body),
    replace: (
      id: number,
      body: { discovered_id: string; end_value: string; start_value: string | null; day: string | null; meter_number: string },
    ) => api.post<MetersPage>(`${point(id)}/replace`, body),
    remove: (id: number, keepValues: boolean, meterNumber: string) =>
      api.post<MetersPage>(`${point(id)}/remove`, { keep_values: keepValues, meter_number: meterNumber }),
    settings: (body: MeterSettings) => api.put<MetersPage>(`${base}/settings`, body),
  };
}
