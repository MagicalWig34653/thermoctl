//! `state.py`.

use jiff::civil::DateTime;
use thermoctl_types::Decimal;

use crate::table::table;
use crate::value::Sql;

table! {
    ZoneState = "zone_state", key(zone_id), on_update(), secret(),
    required {
        zone_id: i64 => Sql::Integer,
        sensor_status_id: i64 => Sql::Integer,
        updated_at: DateTime => Sql::DateTime,
    }
    defaulted {
        temperature_c: Option<Decimal> => Sql::Numeric(5, 2), = None;
        measured_at: Option<DateTime> => Sql::DateTime, = None;
        sensor_stuck: bool => Sql::Boolean, = false;
        window_open: Option<bool> => Sql::Boolean, = None;
        window_open_since: Option<DateTime> => Sql::DateTimeMicro, = None;
        window_alarm: Option<bool> => Sql::Boolean, = None;
        window_alarm_previous_known: Option<bool> => Sql::Boolean, = None;
        window_open_by_temperature: bool => Sql::Boolean, = false;
        window_virtual_since: Option<DateTime> => Sql::DateTimeMicro, = None;
        window_temp_drop_recovered_at: Option<DateTime> => Sql::DateTimeMicro, = None;
        window_temp_drop_silence_until: Option<DateTime> => Sql::DateTimeMicro, = None;
        last_regular_heat_at: Option<DateTime> => Sql::DateTimeMicro, = None;
        regular_heat_history_compacted: bool => Sql::Boolean, = false;
        valve_protection_started_at: Option<DateTime> => Sql::DateTimeMicro, = None;
        last_valve_protection_at: Option<DateTime> => Sql::DateTimeMicro, = None;
        pi_integral: Decimal => Sql::Numeric(12, 6), = Decimal::ZERO;
        pi_last_evaluated_at: Option<DateTime> => Sql::DateTimeMicro, = None;
        pi_setpoint_context_key: Option<String> => Sql::Varchar(255), = None;
        pi_last_control_armed: Option<bool> => Sql::Boolean, = None;
        pi_window_started_at: Option<DateTime> => Sql::DateTimeMicro, = None;
        pi_window_duty: Option<Decimal> => Sql::Numeric(12, 6), = None;
        pi_time_balance_seconds: Decimal => Sql::Numeric(12, 6), = Decimal::ZERO;
        pi_last_switch_at: Option<DateTime> => Sql::DateTimeMicro, = None;
        pi_last_switch_heating: Option<bool> => Sql::Boolean, = None;
        pi_awaiting_boundary_until: Option<DateTime> => Sql::DateTimeMicro, = None;
        pi_last_reset_reason: Option<String> => Sql::Varchar(64), = None;
    }
}

table! {
    /// Adapters only insert; the next control cycle takes and deletes.
    PiManualRequest = "pi_manual_request", key(id), on_update(), secret(),
    required {
        zone_id: i64 => Sql::Integer,
        reason: String => Sql::Varchar(64),
        integral: Decimal => Sql::Numeric(12, 6),
        requested_at: DateTime => Sql::DateTime,
    }
    defaulted { id: i64 => Sql::Integer, = 0; }
}

table! {
    ShadowDecision = "shadow_decision", key(id), on_update(), secret(),
    required {
        decided_at: DateTime => Sql::DateTime,
        zone_id: i64 => Sql::Integer,
        setpoint_reason: String => Sql::Text,
        would_heat: bool => Sql::Boolean,
        outcome_code: String => Sql::Varchar(32),
        reason: String => Sql::Text,
    }
    defaulted {
        id: i64 => Sql::Integer, = 0;
        temperature_c: Option<Decimal> => Sql::Numeric(5, 2), = None;
        setpoint_c: Option<Decimal> => Sql::Numeric(5, 2), = None;
        scheduled_setpoint_c: Option<Decimal> => Sql::Numeric(5, 2), = None;
        solar_setback_k: Option<Decimal> => Sql::Numeric(4, 1), = None;
        previous_would_heat: Option<bool> => Sql::Boolean, = None;
        requested_controller: String => Sql::Varchar(32), = "hysteresis".to_owned();
        effective_controller: String => Sql::Varchar(32), = "hysteresis".to_owned();
        controller_fallback_reason: Option<String> => Sql::Varchar(64), = None;
        pi_error_k: Option<Decimal> => Sql::Numeric(12, 6), = None;
        pi_proportional_term: Option<Decimal> => Sql::Numeric(12, 6), = None;
        pi_integral_before: Option<Decimal> => Sql::Numeric(12, 6), = None;
        pi_integral_after: Option<Decimal> => Sql::Numeric(12, 6), = None;
        pi_raw_duty: Option<Decimal> => Sql::Numeric(12, 6), = None;
        pi_frozen_duty: Option<Decimal> => Sql::Numeric(12, 6), = None;
        pi_window_started_at: Option<DateTime> => Sql::DateTimeMicro, = None;
        pi_time_balance_before_seconds: Option<Decimal> => Sql::Numeric(12, 6), = None;
        pi_time_balance_after_seconds: Option<Decimal> => Sql::Numeric(12, 6), = None;
        pi_state_runtime_seconds: Option<Decimal> => Sql::Numeric(12, 6), = None;
        pi_integrator_action: Option<String> => Sql::Varchar(32), = None;
        pi_min_duration_decision: Option<String> => Sql::Varchar(64), = None;
        pi_reset_reason: Option<String> => Sql::Varchar(64), = None;
        pi_candidate_would_heat: Option<bool> => Sql::Boolean, = None;
        pi_feedforward_duty: Option<Decimal> => Sql::Numeric(12, 6), = None;
    }
}

table! {
    /// What was sent towards an actuator, or deliberately withheld.
    DeviceCommand = "device_command", key(id), on_update(), secret(),
    required {
        sent_at: DateTime => Sql::DateTime,
        source_id: i64 => Sql::Integer,
        zone_name: String => Sql::Varchar(128),
        device_name: String => Sql::Varchar(128),
        command: String => Sql::Varchar(64),
        payload: String => Sql::Text,
        outcome_id: i64 => Sql::Integer,
    }
    defaulted {
        id: i64 => Sql::Integer, = 0;
        reason_code: Option<String> => Sql::Varchar(64), = None;
        episode_id: Option<i64> => Sql::Integer, = None;
        actuator_decision_id: Option<i64> => Sql::Integer, = None;
        zone_id: Option<i64> => Sql::Integer, = None;
        device_id: Option<i64> => Sql::Integer, = None;
        error: Option<String> => Sql::Text, = None;
        reason: Option<String> => Sql::Text, = None;
    }
}
