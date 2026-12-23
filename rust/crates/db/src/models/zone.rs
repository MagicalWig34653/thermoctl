//! `zone.py`, `schedule.py`, `override.py`, `vacation.py` and `absence.py`.

use jiff::civil::DateTime;
use thermoctl_types::Decimal;

use crate::table::table;
use crate::value::{Sql, utcnow};

table! {
    SetpointMode = "setpoint_mode", key(id), on_update(), secret(),
    required {
        code: String => Sql::Varchar(32),
        name: String => Sql::Varchar(64),
    }
    defaulted {
        id: i64 => Sql::Integer, = 0;
        sort_order: i64 => Sql::Integer, = 0;
        is_builtin: bool => Sql::Boolean, = false;
    }
}

table! {
    /// The six control parameters are `None` to inherit the default from `setting`.
    Zone = "zone", key(id), on_update(updated_at), secret(),
    required {
        name: String => Sql::Varchar(64),
        display_name: String => Sql::Varchar(128),
        operating_mode_id: i64 => Sql::Integer,
    }
    defaulted {
        id: i64 => Sql::Integer, = 0;
        created_at: DateTime => Sql::DateTime, = utcnow();
        updated_at: DateTime => Sql::DateTime, = utcnow();
        sensor_failure_enabled: bool => Sql::Boolean, = true;
        sensor_failure_profile_id: Option<i64> => Sql::Integer, = None;
        sensor_failure_emergency_setpoint_c: Option<Decimal> => Sql::Numeric(5, 2), = None;
        sort_order: i64 => Sql::Integer, = 0;
        hysteresis_k: Option<Decimal> => Sql::Numeric(6, 4), = None;
        min_on_seconds: Option<i64> => Sql::Integer, = None;
        min_off_seconds: Option<i64> => Sql::Integer, = None;
        sensor_timeout_seconds: Option<i64> => Sql::Integer, = None;
        temperature_offset_k: Option<Decimal> => Sql::Numeric(4, 2), = None;
        window_resume_delay_seconds: Option<i64> => Sql::Integer, = None;
        window_temp_drop_detection_enabled: bool => Sql::Boolean, = false;
        fault_notifications_enabled: bool => Sql::Boolean, = true;
        solar_gain_factor: Decimal => Sql::Numeric(3, 2), = Decimal::ZERO;
        solar_setback_max_k: Option<Decimal> => Sql::Numeric(3, 1), = None;
        valve_protection_enabled: bool => Sql::Boolean, = false;
        valve_protection_interval_days: i64 => Sql::Integer, = 30;
        valve_protection_duration_minutes: i64 => Sql::Integer, = 10;
        pi_enabled: bool => Sql::Boolean, = false;
        pi_gain_per_k: Decimal => Sql::Numeric(3, 2), = Decimal::new(25, -2);
        pi_integral_time_minutes: i64 => Sql::Integer, = 180;
        pi_min_on_seconds: i64 => Sql::Integer, = 60;
        pi_min_off_seconds: i64 => Sql::Integer, = 60;
        pi_surplus_decay_factor: Decimal => Sql::Numeric(3, 2), = Decimal::new(100, -2);
        pi_integral_separation_k: Decimal => Sql::Numeric(4, 2), = Decimal::new(0, -2);
        pi_feedforward_enabled: bool => Sql::Boolean, = false;
        pi_feedforward_gain: Decimal => Sql::Numeric(5, 4), = Decimal::new(200, -4);
        pi_feedforward_smoothing_hours: i64 => Sql::Integer, = 3;
        pi_pulse_guard_enabled: bool => Sql::Boolean, = false;
    }
}

table! {
    ZoneSetpoint = "zone_setpoint", key(zone_id, setpoint_mode_id), on_update(), secret(),
    required {
        zone_id: i64 => Sql::Integer,
        setpoint_mode_id: i64 => Sql::Integer,
        temperature_c: Decimal => Sql::Numeric(4, 1),
    }
    defaulted {}
}

table! {
    /// Holds until the next point. `weekday` 1 is Monday; the time is local time.
    SchedulePoint = "schedule_point", key(id), on_update(), secret(),
    required {
        zone_id: i64 => Sql::Integer,
        weekday: i64 => Sql::Integer,
        minute_of_day: i64 => Sql::Integer,
        setpoint_mode_id: i64 => Sql::Integer,
    }
    defaulted { id: i64 => Sql::Integer, = 0; }
}

table! {
    /// Exactly one of `setpoint_mode_id` and `temperature_c` is set.
    ZoneOverride = "zone_override", key(id), on_update(), secret(),
    required {
        zone_id: i64 => Sql::Integer,
        starts_at: DateTime => Sql::DateTime,
        source_id: i64 => Sql::Integer,
    }
    defaulted {
        id: i64 => Sql::Integer, = 0;
        absence_id: Option<i64> => Sql::Integer, = None;
        setpoint_mode_id: Option<i64> => Sql::Integer, = None;
        temperature_c: Option<Decimal> => Sql::Numeric(4, 1), = None;
        ends_at: Option<DateTime> => Sql::DateTime, = None;
        cancelled_at: Option<DateTime> => Sql::DateTime, = None;
        created_at: DateTime => Sql::DateTime, = utcnow();
        created_by_user_id: Option<i64> => Sql::Integer, = None;
        created_by_token_id: Option<i64> => Sql::Integer, = None;
    }
}

table! {
    Vacation = "vacation", key(id), on_update(), secret(),
    required {
        starts_at: DateTime => Sql::DateTime,
        ends_at: DateTime => Sql::DateTime,
        setback_temperature_c: Decimal => Sql::Numeric(4, 1),
        source_id: i64 => Sql::Integer,
    }
    defaulted {
        id: i64 => Sql::Integer, = 0;
        cancelled_at: Option<DateTime> => Sql::DateTime, = None;
        created_at: DateTime => Sql::DateTime, = utcnow();
        created_by_user_id: Option<i64> => Sql::Integer, = None;
        created_by_token_id: Option<i64> => Sql::Integer, = None;
    }
}

table! {
    Absence = "absence", key(id), on_update(), secret(),
    required {
        starts_at: DateTime => Sql::DateTime,
        ends_at: DateTime => Sql::DateTime,
        setback_temperature_c: Decimal => Sql::Numeric(4, 1),
        source_id: i64 => Sql::Integer,
    }
    defaulted {
        id: i64 => Sql::Integer, = 0;
        cancelled_at: Option<DateTime> => Sql::DateTime, = None;
        created_at: DateTime => Sql::DateTime, = utcnow();
        created_by_user_id: Option<i64> => Sql::Integer, = None;
        created_by_token_id: Option<i64> => Sql::Integer, = None;
    }
}
