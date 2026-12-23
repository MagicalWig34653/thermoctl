//! The one entry point: an event and a moment turn a state into the next one.

use std::fmt;

use jiff::civil::Date;
use serde::{Deserialize, Serialize};
use thermoctl_types::{Decimal, Rounding, Timestamp};

use crate::clock::{DAY, shift, to_microseconds};
use crate::config::Configuration;
use crate::ingest;
use crate::pi::PiCode;
use crate::schedule::{Override, Vacation, pending_vacation, running_override, vacation_span};
use crate::shadow::{self, outcome::Outcome, relays as failure_relays};
use crate::solar::HourlyForecast;
use crate::state::{PiRequest, State};
use crate::storage::{bounded, bounded_option, stored};

const MINIMUM_TEMPERATURE_C: Decimal = Decimal::new(-200, -1);
const MAXIMUM_TEMPERATURE_C: Decimal = Decimal::new(350, -1);

/// Fields of a setpoint command that carry the room temperature to a valve.
const TEMPERATURE_PROPERTIES: [&str; 4] = [
    "external_temperature_input",
    "external_temperature",
    "remote_temperature",
    "external_measured_room_sensor",
];

/// Something that happened to the installation.
#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(tag = "type", rename_all = "snake_case")]
pub enum Event {
    /// A message of Zigbee2MQTT.
    Mqtt {
        topic: String,
        payload: String,
    },
    /// A control cycle. `forecast` is `None` without a usable forecast.
    Cycle {
        #[serde(default)]
        forecast: Option<Vec<HourlyForecast>>,
    },
    /// Either a fixed temperature or a mode.
    Override {
        zone_id: i64,
        #[serde(default, deserialize_with = "bounded_option")]
        temperature_c: Option<Decimal>,
        #[serde(default)]
        setpoint_mode_id: Option<i64>,
        ends_at: Option<Timestamp>,
    },
    CancelOverride {
        zone_id: i64,
    },
    /// Local calendar days, both included.
    Vacation {
        start_date: Date,
        end_date: Date,
        #[serde(deserialize_with = "bounded")]
        setback_temperature_c: Decimal,
    },
    CancelVacation,
    /// Sets the integral of PI, or resets it if `integral` is `None`.
    PiRequest {
        zone_id: i64,
        #[serde(default, deserialize_with = "bounded_option")]
        integral: Option<Decimal>,
    },
    /// Python tried to send a command. Only recorded here, never sent.
    ///
    /// The core forgets commands by their age at [`Event::Retention`]. It does not know the size
    /// limit of the command log: if that removes every executed `switch` command of a device, the
    /// event source must say so with an executed `switch` command whose payload is empty.
    DeviceCommand {
        device_id: i64,
        command: String,
        payload: String,
        outcome: String,
    },
    /// What Python last sent to a relay with success during an emergency. Ignored for anything
    /// but a relay of a zone in emergency operation, and forgotten when that ends.
    RelayConfirmed {
        zone_id: i64,
        zone_device_id: i64,
        state: Option<bool>,
    },
    /// Forgets what is older than the configured time.
    Retention,
}

/// The event was refused and changed nothing. The message is for people.
#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
pub struct Rejected {
    pub field: &'static str,
    pub notice: String,
}

impl fmt::Display for Rejected {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(f, "{}: {}", self.field, self.notice)
    }
}

impl std::error::Error for Rejected {}

fn rejected(field: &'static str, notice: &str) -> Rejected {
    Rejected {
        field,
        notice: notice.to_owned(),
    }
}

/// The number of decimal places a number is written with.
fn decimal_places(value: Decimal) -> i64 {
    let text = value.to_string();
    let (digits, exponent) = text.split_once('E').unwrap_or((&text, "0"));
    let places = digits.split_once('.').map_or(0, |(_, places)| places.len());
    places as i64 - exponent.parse::<i64>().unwrap_or(0)
}

fn check_temperature(temperature: Decimal) -> Result<Decimal, Rejected> {
    if temperature < MINIMUM_TEMPERATURE_C || temperature > MAXIMUM_TEMPERATURE_C {
        let text = |value: Decimal| value.to_fixed(1).replace('.', ",");
        return Err(Rejected {
            field: "temperatur",
            notice: format!(
                "Die Temperatur muss zwischen {} und {} °C liegen.",
                text(MINIMUM_TEMPERATURE_C),
                text(MAXIMUM_TEMPERATURE_C)
            ),
        });
    }
    if decimal_places(temperature) > 1 {
        return Err(rejected(
            "temperatur",
            "Die Temperatur darf höchstens eine Nachkommastelle haben.",
        ));
    }
    Ok(stored(temperature, 1))
}

/// The relay state in a switch command, in the shapes of Zigbee2MQTT and Meross.
fn switch_state(payload: &str) -> Option<bool> {
    let value: serde_json::Value = serde_json::from_str(payload).ok()?;
    match value.get("state").and_then(|state| state.as_str()) {
        Some("ON") => return Some(true),
        Some("OFF") => return Some(false),
        _ => {}
    }
    let state = value.get("togglex")?.get("onoff")?;
    // Python compares with 1 and 0, and `True == 1`.
    match state.as_bool().map(f64::from).or_else(|| state.as_f64())? {
        1.0 => Some(true),
        0.0 => Some(false),
        _ => None,
    }
}

fn writes_temperature(payload: &str) -> bool {
    serde_json::from_str::<serde_json::Value>(payload).is_ok_and(|value| {
        TEMPERATURE_PROPERTIES
            .iter()
            .any(|name| value.get(name).is_some())
    })
}

/// Calculates the next state and what was decided. A refused event leaves the state as it was.
///
/// `now` is the moment of the event; nothing here reads a clock.
///
/// Zones and assignments missing from the configuration are forgotten, as Python deletes their
/// rows. The event source must therefore not reuse an id before an event was processed without it.
pub fn step(
    configuration: &Configuration,
    mut state: State,
    event: &Event,
    now: Timestamp,
) -> (State, Result<Outcome, Rejected>) {
    state.forget_removed(configuration);
    let result = apply(configuration, &mut state, event, to_microseconds(now));
    (state, result)
}

fn known_zone(configuration: &Configuration, zone_id: i64) -> Result<(), Rejected> {
    if configuration.zones.contains_key(&zone_id) {
        Ok(())
    } else {
        Err(rejected("zone_id", "there is no such zone"))
    }
}

fn apply(
    configuration: &Configuration,
    state: &mut State,
    event: &Event,
    now: Timestamp,
) -> Result<Outcome, Rejected> {
    match event {
        Event::Mqtt { topic, payload } => {
            ingest::receive(configuration, state, topic, payload, now);
        }
        Event::Cycle { forecast } => {
            ingest::advance(configuration, state, now);
            return Ok(shadow::run(configuration, state, forecast.as_deref(), now));
        }
        Event::Override {
            zone_id,
            temperature_c,
            setpoint_mode_id,
            ends_at,
        } => {
            known_zone(configuration, *zone_id)?;
            if setpoint_mode_id.is_some_and(|id| !configuration.modes.contains_key(&id)) {
                return Err(rejected("setpoint_mode_id", "there is no such mode"));
            }
            let temperature_c = temperature_c.map(check_temperature).transpose()?;
            state.counters.zone_override += 1;
            state.overrides.push(Override {
                id: state.counters.zone_override,
                zone_id: *zone_id,
                setpoint_mode_id: *setpoint_mode_id,
                temperature_c,
                starts_at: now,
                ends_at: ends_at.map(to_microseconds),
                cancelled_at: None,
                created_at: now,
            });
        }
        Event::CancelOverride { zone_id } => {
            let id = running_override(&state.overrides, *zone_id, now).map(|entry| entry.id);
            if let Some(entry) = state.overrides.iter_mut().find(|e| Some(e.id) == id) {
                entry.cancelled_at = Some(now);
            }
        }
        Event::Vacation {
            start_date,
            end_date,
            setback_temperature_c,
        } => add_vacation(
            configuration,
            state,
            (*start_date, *end_date),
            *setback_temperature_c,
            now,
        )?,
        Event::CancelVacation => {
            let id = pending_vacation(&state.vacations, now).map(|entry| entry.id);
            if let Some(entry) = state.vacations.iter_mut().find(|e| Some(e.id) == id) {
                entry.cancelled_at = Some(now);
            }
        }
        Event::PiRequest { zone_id, integral } => {
            known_zone(configuration, *zone_id)?;
            let (reason, value) = match integral {
                Some(value) => (PiCode::ManualSet, *value),
                None => (PiCode::ManualReset, Decimal::ZERO),
            };
            if value < Decimal::ZERO || value > Decimal::ONE {
                let notice = "Der I-Anteil muss zwischen 0 und 1 liegen.";
                return Err(rejected("value", notice));
            }
            let value = value.quantize(6, Rounding::HalfEven).unwrap_or(value);
            state.zones.entry(*zone_id).or_default().pi_request = Some(PiRequest {
                reason,
                integral: stored(value, 6),
            });
        }
        Event::DeviceCommand {
            device_id,
            command,
            payload,
            outcome,
        } => {
            let device = state.devices.entry(*device_id).or_default();
            // A failed attempt may still have reached the device; a suppressed one cannot.
            if command == "setpoint" && outcome != "suppressed" && writes_temperature(payload) {
                device.last_external_write_at = device.last_external_write_at.max(Some(now));
            }
            let newest = device.last_switch.is_none_or(|(sent_at, _)| now >= sent_at);
            if command == "switch" && outcome == "executed" && newest {
                device.last_switch = Some((now, switch_state(payload)));
            }
        }
        Event::RelayConfirmed {
            zone_id,
            zone_device_id,
            state: relay,
        } => {
            let relay_of_the_zone = configuration
                .zones
                .get(zone_id)
                .is_some_and(|zone| failure_relays(configuration, zone).contains(zone_device_id));
            if relay_of_the_zone
                && let Some(zone) = state.zones.get_mut(zone_id)
                && zone
                    .sensor_failure
                    .as_ref()
                    .is_some_and(|row| row.stage.is_emergency())
                && let Some(actuator) = zone.actuators.get_mut(zone_device_id)
            {
                actuator.last_successful_command_state = *relay;
            }
        }
        Event::Retention => forget(configuration, state, now),
    }
    Ok(Outcome::default())
}

fn add_vacation(
    configuration: &Configuration,
    state: &mut State,
    (first_day, last_day): (Date, Date),
    setback: Decimal,
    now: Timestamp,
) -> Result<(), Rejected> {
    if last_day < first_day {
        let notice = "Das Ende darf nicht vor dem Beginn liegen.";
        return Err(rejected("end_date", notice));
    }
    let setback_temperature_c = check_temperature(setback)?;
    if pending_vacation(&state.vacations, now).is_some() {
        return Err(rejected(
            "start_date",
            "Es gibt bereits einen laufenden oder geplanten Urlaub -- erst den bestehenden \
             beenden.",
        ));
    }
    let (starts_at, ends_at) = vacation_span(first_day, last_day, &configuration.time_zone)
        .ok_or_else(|| rejected("end_date", "the days are out of range"))?;
    state.counters.vacation += 1;
    state.vacations.push(Vacation {
        id: state.counters.vacation,
        starts_at,
        ends_at,
        setback_temperature_c,
        cancelled_at: None,
    });
    Ok(())
}

fn forget(configuration: &Configuration, state: &mut State, now: Timestamp) {
    let settings = &configuration.settings;
    let before = |days: i32| shift(now, -i64::from(days) * DAY);
    let decisions = before(settings.shadow_decision_retention_days);
    for history in state.history.values_mut() {
        history.forget_before(decisions);
    }
    let commands = before(settings.command_log_retention_days);
    for device in state.devices.values_mut() {
        device.compared = device.compared.split_off(&decisions);
        device.last_external_write_at = device.last_external_write_at.filter(|at| *at >= commands);
        device.last_switch = device.last_switch.filter(|(at, _)| *at >= commands);
        if settings.measurement_retention_days != 0 {
            let readings = before(settings.measurement_retention_days);
            device.temperatures.forget_before(readings);
            device.contacts.forget_before(readings);
        }
    }
}
