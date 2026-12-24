//! From readings to the state of the zones (`thermoctl/services/ingest.py`).

use thermoctl_types::{Decimal, SensorStatus, Timestamp};

use crate::clock::{HOUR, MINUTE, elapsed, seconds, shift};
use crate::config::{Configuration, DeviceRole, Settings, Zone};
use crate::reading::{Value, device_of, readings};
use crate::sensor::{
    FUTURE_TOLERANCE_SECONDS, RoomTemperature, SensorInput, room_temperature, sensor_state,
    stuck_reading, window_alarm,
};
use crate::state::{DeviceMemory, Reading, State, ZoneState};
use crate::window_drop::{
    MAX_PLAUSIBLE_DROP_K, history_cutoff, recovery_comparison_expired, temperature_dropped_since,
    temperature_recovered, window_open_suspected,
};

/// Stores the readings of a message. Messages of unknown devices are ignored.
pub(crate) fn receive(
    configuration: &Configuration,
    state: &mut State,
    topic: &str,
    payload: &str,
    received_at: Timestamp,
) {
    let Some(device) = device_of(topic, &configuration.base_topic).and_then(|name| {
        configuration
            .devices
            .values()
            .find(|device| device.external_id == name)
    }) else {
        return;
    };
    let Some(message) = readings(payload, received_at) else {
        return;
    };
    let memory = state.devices.entry(device.id).or_default();
    let measured_at = message.measured_at;
    for value in message.values {
        match value {
            Value::Temperature(value) => memory.temperatures.insert(Reading { measured_at, value }),
            Value::Contact(value) => memory.contacts.insert(Reading { measured_at, value }),
        }
    }
}

/// Later readings are from the future and do not count.
fn newest_until(now: Timestamp) -> Timestamp {
    shift(now, FUTURE_TOLERANCE_SECONDS)
}

pub(crate) fn latest_temperature(
    state: &State,
    device_id: i64,
    now: Timestamp,
) -> Option<&Reading<Decimal>> {
    let device = state.devices.get(&device_id)?;
    device.temperatures.until(newest_until(now)).last()
}

fn sensor_input(state: &State, device_id: i64, now: Timestamp) -> SensorInput {
    let reading = latest_temperature(state, device_id, now);
    SensorInput {
        value: reading.and_then(|reading| reading.value),
        measured_at: reading.map(|reading| reading.measured_at),
    }
}

pub(crate) fn zone_room(
    state: &State,
    zone: &Zone,
    now: Timestamp,
    timeout_seconds: i64,
) -> RoomTemperature {
    let inputs: Vec<SensorInput> = zone
        .temperature_sources
        .iter()
        .map(|id| sensor_input(state, *id, now))
        .collect();
    room_temperature(&inputs, now, timeout_seconds)
}

/// The outdoor temperature with its status.
pub(crate) fn outdoor(
    configuration: &Configuration,
    state: &State,
    now: Timestamp,
) -> (SensorStatus, Option<Decimal>) {
    let settings = &configuration.settings;
    let reading = settings
        .outdoor_temperature_source_device_id
        .and_then(|id| latest_temperature(state, id, now));
    let status = sensor_state(
        reading.map(|reading| reading.measured_at),
        now,
        settings.default_sensor_timeout_seconds.into(),
    );
    (status, reading.and_then(|reading| reading.value))
}

fn values(readings: &[Reading<Decimal>]) -> impl Iterator<Item = (Timestamp, Decimal)> {
    readings
        .iter()
        .filter_map(|reading| Some((reading.measured_at, reading.value?)))
}

fn is_stuck(state: &State, device_id: i64, now: Timestamp, duration_hours: i64) -> bool {
    let Some(device) = state.devices.get(&device_id) else {
        return false;
    };
    let cutoff = shift(now, -duration_hours * HOUR);
    let covered = !device.temperatures.until(cutoff).is_empty();
    let values: Vec<Decimal> = values(device.temperatures.between(cutoff, now))
        .map(|(_, value)| value)
        .collect();
    stuck_reading(&values, covered)
}

/// Whether the window counts as open, and what the detection by temperature remembers.
#[derive(Debug, Clone, Copy, Default)]
struct WindowVerdict {
    effective: Option<bool>,
    virtual_since: Option<Timestamp>,
    silence_until: Option<Timestamp>,
    recovered_at: Option<Timestamp>,
}

/// One open contact is enough. Otherwise a contact that is stale or missing makes it unknown.
fn contacts_open(
    state: &State,
    device_ids: &[i64],
    now: Timestamp,
    timeout_seconds: i64,
) -> Option<bool> {
    let mut unknown = false;
    for device_id in device_ids {
        let closed = state
            .devices
            .get(device_id)
            .and_then(|device| device.contacts.until(newest_until(now)).last())
            .filter(|r| sensor_state(Some(r.measured_at), now, timeout_seconds) == SensorStatus::Ok)
            .and_then(|reading| reading.value);
        match closed {
            Some(false) => return Some(true),
            Some(true) => {}
            None => unknown = true,
        }
    }
    if unknown { None } else { Some(false) }
}

/// Every sensor is judged on its own: one that drops out or returns moves the mean of the room,
/// which must not look like an open window.
fn window_by_temperature(
    state: &State,
    zone: &Zone,
    zone_state: &ZoneState,
    settings: &Settings,
    now: Timestamp,
    room_usable: bool,
) -> WindowVerdict {
    let closed = WindowVerdict {
        effective: Some(false),
        ..WindowVerdict::default()
    };
    let window_minutes = i64::from(settings.window_temp_drop_window_minutes);
    let recovered_at = zone_state
        .window_temp_drop_recovered_at
        .filter(|at| !recovery_comparison_expired(*at, now, window_minutes));
    if zone.temperature_sources.is_empty() {
        return WindowVerdict {
            recovered_at,
            ..closed
        };
    }

    let opened_at = zone_state.window_virtual_since;
    let open_for = opened_at.map(|opened_at| elapsed(opened_at, now));
    let minutes = |count: i32| i64::from(count) * MINUTE;
    let longest = seconds(minutes(settings.window_temp_drop_max_suspected_minutes));
    if open_for.is_some_and(|duration| duration >= longest) {
        let silence = minutes(settings.window_temp_drop_silence_minutes);
        return WindowVerdict {
            silence_until: Some(shift(now, silence)),
            ..closed
        };
    }
    let silence_until = zone_state.window_temp_drop_silence_until;
    if silence_until.is_some_and(|until| now < until) {
        return WindowVerdict {
            silence_until,
            ..closed
        };
    }

    let threshold = settings.window_temp_drop_threshold_k;
    let cutoff = history_cutoff(opened_at.unwrap_or(now), window_minutes);
    for device_id in &zone.temperature_sources {
        let samples: Vec<(Timestamp, Decimal)> = state
            .devices
            .get(device_id)
            .map(|device| values(device.temperatures.between(cutoff, now)).collect())
            .unwrap_or_default();
        if let Some(opened_at) = opened_at {
            if temperature_recovered(&samples, opened_at, now, window_minutes, threshold) {
                return WindowVerdict {
                    recovered_at: Some(now),
                    ..closed
                };
            }
            continue;
        }
        let cap = MAX_PLAUSIBLE_DROP_K;
        let fell_again = |closed_at| temperature_dropped_since(&samples, closed_at, now, threshold);
        if window_open_suspected(&samples, now, window_minutes, threshold, cap)
            && recovered_at.is_none_or(fell_again)
        {
            return WindowVerdict {
                virtual_since: Some(now),
                ..closed
            };
        }
    }

    let delay = seconds(minutes(settings.window_temp_drop_heating_off_minutes));
    WindowVerdict {
        effective: Some(
            room_usable && open_for.is_some_and(|open| delay <= open && open < longest),
        ),
        virtual_since: opened_at,
        silence_until: None,
        recovered_at,
    }
}

fn window(
    state: &State,
    zone: &Zone,
    zone_state: &ZoneState,
    settings: &Settings,
    now: Timestamp,
    room: &RoomTemperature,
    timeout_seconds: i64,
) -> WindowVerdict {
    let contacts: Vec<i64> = zone
        .devices_as(DeviceRole::WindowContact)
        .map(|assignment| assignment.device_id)
        .collect();
    if !contacts.is_empty() {
        // A real contact governs alone, even if it is unknown.
        return WindowVerdict {
            effective: contacts_open(state, &contacts, now, timeout_seconds),
            ..WindowVerdict::default()
        };
    }
    if !zone.window_temp_drop_detection_enabled {
        return WindowVerdict::default();
    }
    let usable = room.status == SensorStatus::Ok;
    window_by_temperature(state, zone, zone_state, settings, now, usable)
}

/// Derives the current state of every zone from the readings.
pub(crate) fn advance(configuration: &Configuration, state: &mut State, now: Timestamp) {
    let (outdoor_status, outdoor_c) = outdoor(configuration, state, now);
    let outdoor_c = outdoor_c.filter(|_| outdoor_status == SensorStatus::Ok);
    for zone in configuration.zones.values() {
        let previous = state
            .zones
            .get(&zone.id)
            .and_then(|memory| memory.zone_state.clone());
        let next = advance_zone(configuration, state, zone, previous, outdoor_c, now);
        state.zones.entry(zone.id).or_default().zone_state = Some(next);
    }
}

fn advance_zone(
    configuration: &Configuration,
    state: &State,
    zone: &Zone,
    previous: Option<ZoneState>,
    outdoor_c: Option<Decimal>,
    now: Timestamp,
) -> ZoneState {
    let settings = &configuration.settings;
    let timeout = configuration.parameters(zone).sensor_timeout_seconds;
    let room = zone_room(state, zone, now, timeout);
    let mut next = previous
        .clone()
        .unwrap_or_else(|| ZoneState::new(room.status));

    if room.status == SensorStatus::Ok {
        next.temperature_c = room.mean;
        next.measured_at = room.measured_at;
    } else {
        // The newest value any sensor has, never a mean of stale ones.
        let mut last_known: Option<&Reading<Decimal>> = None;
        for id in &zone.temperature_sources {
            if let Some(reading) = latest_temperature(state, *id, now)
                && last_known.is_none_or(|known| reading.measured_at > known.measured_at)
            {
                last_known = Some(reading);
            }
        }
        next.temperature_c = last_known.and_then(|reading| reading.value);
        next.measured_at = last_known.map(|reading| reading.measured_at);
    }
    next.sensor_status = room.status;
    next.sensor_stuck = zone.temperature_sources.iter().any(|id| {
        sensor_input(state, *id, now).status(now, timeout) == SensorStatus::Ok
            && is_stuck(state, *id, now, settings.stuck_reading_hours.into())
    });

    let window = window(state, zone, &next, settings, now, &room, timeout);
    if next.window_virtual_since.is_some() && window.virtual_since.is_none() {
        // An inferred opening must not lend its clock to a real contact.
        next.window_open_since = None;
    }
    match window.effective {
        Some(true) => next.window_open_since = next.window_open_since.or(Some(now)),
        Some(false) => next.window_open_since = None,
        // Unknown is no all-clear: the clock keeps running.
        None => {}
    }
    next.window_open = window.effective;
    next.window_open_by_temperature = window.virtual_since.is_some();
    next.window_virtual_since = window.virtual_since;
    next.window_temp_drop_silence_until = window.silence_until;
    next.window_temp_drop_recovered_at = window.recovered_at;
    next.window_alarm_previous_known = next.window_alarm.or(next.window_alarm_previous_known);
    next.window_alarm = window_alarm(
        window.effective,
        next.window_open_since,
        now,
        settings.window_alarm_open_minutes.into(),
        outdoor_c,
        settings.window_alarm_outdoor_threshold_c,
    );
    next.store(previous.as_ref());
    next
}

/// Seconds since a contact of the zone last changed from open to closed.
pub(crate) fn window_closed_for(state: &State, zone: &Zone, now: Timestamp) -> Option<i64> {
    let last_closed = zone
        .devices_as(DeviceRole::WindowContact)
        .filter_map(|assignment| state.devices.get(&assignment.device_id))
        .filter_map(|device: &DeviceMemory| {
            let mut last_closed = None;
            let mut was_open = false;
            for reading in device.contacts.until(newest_until(now)) {
                let Some(closed) = reading.value else {
                    continue;
                };
                if closed && was_open {
                    last_closed = Some(reading.measured_at);
                }
                was_open = !closed;
            }
            last_closed
        })
        .max()?;
    Some(crate::clock::whole_seconds(last_closed, now).max(0))
}
