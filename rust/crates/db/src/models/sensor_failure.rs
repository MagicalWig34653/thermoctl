//! `sensor_failure.py`.

use jiff::civil::DateTime;
use thermoctl_types::Decimal;

use crate::table::table;
use crate::value::Sql;

table! {
    SensorFailureProfile = "sensor_failure_profile", key(id), on_update(), secret(),
    required {
        name: String => Sql::Varchar(128),
        version: i64 => Sql::Integer,
        fixed_on_seconds: i64 => Sql::Integer,
        fixed_off_seconds: i64 => Sql::Integer,
        recovery_seconds: i64 => Sql::Integer,
        recovery_samples: i64 => Sql::Integer,
        warm_restart_hysteresis_k: Decimal => Sql::Numeric(6, 4),
    }
    defaulted { id: i64 => Sql::Integer, = 0; }
}

table! {
    SensorFailureCurvePoint = "sensor_failure_curve_point", key(id), on_update(), secret(),
    required {
        profile_id: i64 => Sql::Integer,
        outdoor_c: Decimal => Sql::Numeric(5, 2),
        on_seconds: i64 => Sql::Integer,
        off_seconds: i64 => Sql::Integer,
    }
    defaulted { id: i64 => Sql::Integer, = 0; }
}

table! {
    SensorFailureEpisode = "sensor_failure_episode", key(id), on_update(), secret(),
    required {
        zone_name: String => Sql::Varchar(128),
        started_at: DateTime => Sql::DateTime,
        trigger_kind: String => Sql::Varchar(32),
        profile_version: i64 => Sql::Integer,
        fixed_on_seconds: i64 => Sql::Integer,
        fixed_off_seconds: i64 => Sql::Integer,
        recovery_seconds: i64 => Sql::Integer,
        recovery_samples: i64 => Sql::Integer,
        warm_restart_hysteresis_k: Decimal => Sql::Numeric(6, 4),
        emergency_setpoint_c: Decimal => Sql::Numeric(5, 2),
        sensor_timeout_seconds: i64 => Sql::Integer,
    }
    defaulted {
        id: i64 => Sql::Integer, = 0;
        zone_id: Option<i64> => Sql::Integer, = None;
        ended_at: Option<DateTime> => Sql::DateTime, = None;
        ended_reason_code: Option<String> => Sql::Varchar(64), = None;
        notification_state: String => Sql::Varchar(32), = "offen".to_owned();
        source_device_id: Option<i64> => Sql::Integer, = None;
        source_device_name: Option<String> => Sql::Varchar(128), = None;
    }
}

table! {
    ZoneSensorFailureState = "zone_sensor_failure_state", key(zone_id), on_update(), secret(),
    required { zone_id: i64 => Sql::Integer, }
    defaulted {
        episode_id: Option<i64> => Sql::Integer, = None;
        stage: String => Sql::Varchar(32), = "normal".to_owned();
        failure_started_at: Option<DateTime> => Sql::DateTime, = None;
        active_source_device_id: Option<i64> => Sql::Integer, = None;
        source_measured_at: Option<DateTime> => Sql::DateTime, = None;
        recovery_started_at: Option<DateTime> => Sql::DateTime, = None;
        last_counted_measurement_at: Option<DateTime> => Sql::DateTime, = None;
        recovery_sample_count: i64 => Sql::Integer, = 0;
        handover_due_signalled: bool => Sql::Boolean, = false;
    }
}

table! {
    ActuatorEmergencyState = "actuator_emergency_state", key(zone_device_id), on_update(),
    secret(),
    required {
        zone_device_id: i64 => Sql::Integer,
        episode_id: i64 => Sql::Integer,
        profile_version: i64 => Sql::Integer,
    }
    defaulted {
        armed_episode_id: Option<i64> => Sql::Integer, = None;
        phase: Option<String> => Sql::Varchar(8), = None;
        phase_deadline_at: Option<DateTime> => Sql::DateTime, = None;
        on_seconds: Option<i64> => Sql::Integer, = None;
        off_seconds: Option<i64> => Sql::Integer, = None;
        cycle_source: Option<String> => Sql::Varchar(16), = None;
        warm_locked: Option<bool> => Sql::Boolean, = None;
        simulated_phase: Option<String> => Sql::Varchar(8), = None;
        simulated_phase_deadline_at: Option<DateTime> => Sql::DateTime, = None;
        simulated_on_seconds: Option<i64> => Sql::Integer, = None;
        simulated_off_seconds: Option<i64> => Sql::Integer, = None;
        simulated_cycle_source: Option<String> => Sql::Varchar(16), = None;
        simulated_warm_locked: Option<bool> => Sql::Boolean, = None;
        handover_attempted_at: Option<DateTime> => Sql::DateTime, = None;
        handover_result: Option<String> => Sql::Varchar(64), = None;
        handover_previous_operating_mode: Option<String> => Sql::Varchar(64), = None;
        restore_attempted_at: Option<DateTime> => Sql::DateTime, = None;
        restore_result: Option<String> => Sql::Varchar(64), = None;
        simulated_handover_attempted_at: Option<DateTime> => Sql::DateTime, = None;
        last_successful_command_state: Option<bool> => Sql::Boolean, = None;
        last_successful_command_at: Option<DateTime> => Sql::DateTime, = None;
        simulated_last_command_state: Option<bool> => Sql::Boolean, = None;
        simulated_last_command_at: Option<DateTime> => Sql::DateTime, = None;
        last_evaluated_at: Option<DateTime> => Sql::DateTime, = None;
    }
}

table! {
    ActuatorDecision = "actuator_decision", key(id), on_update(), secret(),
    required {
        zone_name: String => Sql::Varchar(128),
        device_name: String => Sql::Varchar(128),
        decided_at: DateTime => Sql::DateTime,
        action: String => Sql::Varchar(32),
        reason_code: String => Sql::Varchar(64),
        reason: String => Sql::Text,
        simulated: bool => Sql::Boolean,
        profile_version: i64 => Sql::Integer,
    }
    defaulted {
        id: i64 => Sql::Integer, = 0;
        episode_id: Option<i64> => Sql::Integer, = None;
        zone_device_id: Option<i64> => Sql::Integer, = None;
        phase: Option<String> => Sql::Varchar(8), = None;
        phase_deadline_at: Option<DateTime> => Sql::DateTime, = None;
        cycle_source: Option<String> => Sql::Varchar(16), = None;
        on_seconds: Option<i64> => Sql::Integer, = None;
        off_seconds: Option<i64> => Sql::Integer, = None;
        outdoor_c: Option<Decimal> => Sql::Numeric(5, 2), = None;
    }
}

table! {
    SensorFailureSourceComparison = "sensor_failure_source_comparison", key(id), on_update(),
    secret(),
    required {
        zone_name: String => Sql::Varchar(128),
        device_name: String => Sql::Varchar(128),
        measured_at: DateTime => Sql::DateTime,
        echo: bool => Sql::Boolean,
        usable: bool => Sql::Boolean,
    }
    defaulted {
        id: i64 => Sql::Integer, = 0;
        zone_id: Option<i64> => Sql::Integer, = None;
        device_id: Option<i64> => Sql::Integer, = None;
        wall_probe_c: Option<Decimal> => Sql::Numeric(5, 2), = None;
        raw_c: Option<Decimal> => Sql::Numeric(5, 2), = None;
        corrected_c: Option<Decimal> => Sql::Numeric(5, 2), = None;
    }
}
