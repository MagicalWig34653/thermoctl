//! What the adapters send to a device (`domain/device_payloads.py`, the emergency payloads of
//! `integrations/actuators.py`).

use thermoctl_types::{Decimal, Rounding};

use crate::pyjson::Json;

/// Range and step the thermostatic valves accept.
pub const THERMOSTAT_MIN_SETPOINT_C: Decimal = Decimal::new(5, 0);
pub const THERMOSTAT_MAX_SETPOINT_C: Decimal = Decimal::new(30, 0);
const SETPOINT_STEP_C: Decimal = Decimal::new(5, -1);

pub fn accepted_setpoint(value: Decimal) -> bool {
    THERMOSTAT_MIN_SETPOINT_C <= value && value <= THERMOSTAT_MAX_SETPOINT_C
}

/// The nearest step the device accepts. A value too large to step stays as it is; the range
/// check of the caller refuses it.
pub fn quantized_setpoint(value: Decimal) -> Decimal {
    value
        .checked_div(SETPOINT_STEP_C)
        .and_then(to_integral)
        .map_or(value, |steps| steps * SETPOINT_STEP_C)
}

/// `Decimal.to_integral_value`: a number without fraction digits keeps its exponent, which
/// decides how the product is written (`465`, not `465.0`).
fn to_integral(value: Decimal) -> Option<Decimal> {
    let text = value.to_string();
    let has_fraction_digits = text.contains("E-") || (text.contains('.') && !text.contains('E'));
    if has_fraction_digits {
        value.quantize(0, Rounding::HalfUp)
    } else {
        Some(value)
    }
}

/// The on/off command of a relay behind Zigbee2MQTT.
pub fn switch(on: bool) -> Json {
    Json::object([("state", Json::text(if on { "ON" } else { "OFF" }))])
}

pub fn thermostat(on: bool, setpoint_c: Decimal, has_system_mode: bool) -> Json {
    if !on {
        return if has_system_mode {
            Json::object([("system_mode", Json::text("off"))])
        } else {
            // The lowest setpoint the device accepts is the only way to stop it.
            Json::object([(
                "occupied_heating_setpoint",
                Json::number(THERMOSTAT_MIN_SETPOINT_C),
            )])
        };
    }
    let setpoint = Json::number(quantized_setpoint(setpoint_c));
    if has_system_mode {
        Json::object([
            ("occupied_heating_setpoint", setpoint),
            ("system_mode", Json::text("heat")),
        ])
    } else {
        Json::object([("occupied_heating_setpoint", setpoint)])
    }
}

/// `Appliance.Control.ToggleX` of a Meross socket.
pub fn toggle(channel: i64, on: bool) -> Json {
    Json::object([(
        "togglex",
        Json::object([
            ("channel", Json::Int(channel)),
            ("onoff", Json::Int(on.into())),
        ]),
    )])
}

pub fn handover(setpoint_c: Decimal) -> Json {
    Json::object([
        ("operating_mode", Json::text("manual")),
        (
            "occupied_heating_setpoint",
            Json::number(quantized_setpoint(setpoint_c)),
        ),
    ])
}

/// Only the operating mode; the setpoint follows on its own path.
pub fn restore(operating_mode: &str) -> Json {
    Json::object([("operating_mode", Json::text(operating_mode))])
}
