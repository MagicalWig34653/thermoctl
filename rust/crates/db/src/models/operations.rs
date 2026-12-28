//! `operations.py`, `lookup.py`, `change_log.py`, `integration_function.py` and
//! `schema_state.rollback_compatibility`.

use jiff::civil::DateTime;
use thermoctl_types::Decimal;

use crate::table::table;
use crate::value::{Sql, utcnow};

table! {
    /// Exactly one row, id 1.
    Setting = "setting", key(id), on_update(updated_at),
    secret(notify_webhook, notify_webhook_token, meross_password),
    required { frost_protection_mode_id: i64 => Sql::Integer, }
    defaulted {
        id: i64 => Sql::Integer, = 1;
        sensor_failure_default_profile_id: Option<i64> => Sql::Integer, = None;
        sensor_failure_default_emergency_setpoint_c: Decimal => Sql::Numeric(5, 2),
            = Decimal::new(20, 0);
        timezone: String => Sql::Varchar(64), = "Europe/Berlin".to_owned();
        polling_interval_seconds: i64 => Sql::Integer, = 30;
        default_hysteresis_k: Decimal => Sql::Numeric(6, 4), = Decimal::new(30, -2);
        default_min_on_seconds: i64 => Sql::Integer, = 300;
        default_min_off_seconds: i64 => Sql::Integer, = 300;
        default_sensor_timeout_seconds: i64 => Sql::Integer, = 1800;
        default_window_resume_delay_seconds: i64 => Sql::Integer, = 120;
        stuck_reading_hours: i64 => Sql::Integer, = 12;
        session_lifetime_seconds: i64 => Sql::Integer, = 1_209_600;
        control_armed: bool => Sql::Boolean, = false;
        measurement_retention_days: i64 => Sql::Integer, = 30;
        shadow_decision_retention_days: i64 => Sql::Integer, = 365;
        command_log_retention_days: i64 => Sql::Integer, = 1095;
        command_log_max_mb: i64 => Sql::Integer, = 2048;
        shadow_interval_seconds: i64 => Sql::Integer, = 60;
        cluster_takeover_cycles: i64 => Sql::Integer, = 5;
        assumed_relay_lifetime_operations: i64 => Sql::Integer, = 500_000;
        temporary_setpoint_until_next_switch: i64 => Sql::Integer, = 1;
        temporary_setpoint_minutes: i64 => Sql::Integer, = 120;
        solar_forecast_enabled: bool => Sql::Boolean, = false;
        solar_forecast_latitude: Option<Decimal> => Sql::Numeric(6, 3), = None;
        solar_forecast_longitude: Option<Decimal> => Sql::Numeric(6, 3), = None;
        solar_setback_lookahead_hours: i64 => Sql::Integer, = 3;
        default_solar_setback_max_k: Decimal => Sql::Numeric(3, 1), = Decimal::new(20, -1);
        notify_sensor_faults: bool => Sql::Boolean, = true;
        notify_bridge_faults: bool => Sql::Boolean, = true;
        notify_command_failures: bool => Sql::Boolean, = true;
        notify_stuck_sensor: bool => Sql::Boolean, = true;
        notify_window_alarm: bool => Sql::Boolean, = true;
        notify_tenant_reports: bool => Sql::Boolean, = true;
        outdoor_temperature_source_device_id: Option<i64> => Sql::Integer, = None;
        window_alarm_open_minutes: i64 => Sql::Integer, = 30;
        window_alarm_outdoor_threshold_c: Decimal => Sql::Numeric(4, 1), = Decimal::new(50, -1);
        window_temp_drop_window_minutes: i64 => Sql::Integer, = 15;
        window_temp_drop_threshold_k: Decimal => Sql::Numeric(3, 1), = Decimal::new(8, -1);
        window_temp_drop_heating_off_minutes: i64 => Sql::Integer, = 60;
        window_temp_drop_max_suspected_minutes: i64 => Sql::Integer, = 120;
        window_temp_drop_silence_minutes: i64 => Sql::Integer, = 60;
        notify_webhook: Option<String> => Sql::Varchar(2048), = None;
        notify_webhook_token: Option<String> => Sql::Varchar(512), = None;
        meross_api_base: Option<String> => Sql::Varchar(2048), = None;
        meross_email: Option<String> => Sql::Varchar(254), = None;
        meross_password: Option<String> => Sql::Varchar(512), = None;
        notify_last_attempt_at: Option<DateTime> => Sql::DateTime, = None;
        notify_last_ok: Option<bool> => Sql::Boolean, = None;
        notify_last_error: Option<String> => Sql::Varchar(255), = None;
        meter_flow_alert_enabled: bool => Sql::Boolean, = true;
        meter_flow_alert_hours: i64 => Sql::Integer, = 6;
        meter_cutoff_month: i64 => Sql::Integer, = 12;
        meter_cutoff_day: i64 => Sql::Integer, = 31;
        meter_reading_retention_days: i64 => Sql::Integer, = 30;
        meter_day_retention_days: i64 => Sql::Integer, = 1095;
        updated_at: DateTime => Sql::DateTime, = utcnow();
    }
}

table! {
    /// Exactly one row, id 1: who leads. See [`crate::rules`].
    ClusterClaim = "cluster_claim", key(id), on_update(), secret(),
    required { expires_at: DateTime => Sql::DateTime, }
    defaulted {
        id: i64 => Sql::Integer, = 1;
        holder_id: String => Sql::Varchar(64), = String::new();
    }
}

table! {
    AuditEvent = "audit_event", key(id), on_update(), secret(),
    required {
        source_id: i64 => Sql::Integer,
        action: String => Sql::Varchar(64),
        object_type: String => Sql::Varchar(64),
        summary: String => Sql::Varchar(255),
    }
    defaulted {
        id: i64 => Sql::Integer, = 0;
        occurred_at: DateTime => Sql::DateTime, = utcnow();
        actor_user_id: Option<i64> => Sql::Integer, = None;
        actor_token_id: Option<i64> => Sql::Integer, = None;
        object_id: Option<String> => Sql::Varchar(64), = None;
        detail: Option<String> => Sql::Text, = None;
    }
}

table! {
    ChangeLog = "change_log", key(id), on_update(), secret(),
    required {
        source_id: i64 => Sql::Integer,
        change_type: String => Sql::Varchar(32),
        summary: String => Sql::Text,
        revertible: bool => Sql::Boolean,
    }
    defaulted {
        id: i64 => Sql::Integer, = 0;
        occurred_at: DateTime => Sql::DateTime, = utcnow();
        actor_user_id: Option<i64> => Sql::Integer, = None;
        actor_token_id: Option<i64> => Sql::Integer, = None;
        zone_id: Option<i64> => Sql::Integer, = None;
        zone_name: Option<String> => Sql::Varchar(255), = None;
        object_ref: Option<String> => Sql::Varchar(64), = None;
        not_revertible_reason: Option<String> => Sql::Varchar(255), = None;
        reverted_at: Option<DateTime> => Sql::DateTime, = None;
        reverted_by_id: Option<i64> => Sql::Integer, = None;
        reverts_id: Option<i64> => Sql::Integer, = None;
        forced: bool => Sql::Boolean, = false;
    }
}

table! {
    ChangeLogField = "change_log_field", key(id), on_update(), secret(),
    required {
        change_id: i64 => Sql::Integer,
        field: String => Sql::Varchar(64),
    }
    defaulted {
        id: i64 => Sql::Integer, = 0;
        before_value: Option<String> => Sql::Varchar(512), = None;
        after_value: Option<String> => Sql::Varchar(512), = None;
    }
}

table! {
    IntegrationFunction = "integration_function", key(integration, function), on_update(),
    secret(),
    required {
        integration: String => Sql::Varchar(32),
        function: String => Sql::Varchar(64),
        enabled: bool => Sql::Boolean,
    }
    defaulted {}
}

table! {
    IntegrationFunctionZone = "integration_function_zone", key(integration, function, zone_id),
    on_update(), secret(),
    required {
        integration: String => Sql::Varchar(32),
        function: String => Sql::Varchar(64),
        zone_id: i64 => Sql::Integer,
        enabled: bool => Sql::Boolean,
    }
    defaulted {}
}

table! {
    /// Written by Alembic only.
    SchemaRollbackCompatibility = "schema_rollback_compatibility", key(revision), on_update(),
    secret(),
    required {
        revision: String => Sql::Varchar(32),
        previous_revision: String => Sql::Varchar(32),
    }
    defaulted {}
}

table! {
    OperatingMode = "operating_mode", key(id), on_update(), secret(),
    required {
        code: String => Sql::Varchar(32),
        label: String => Sql::Varchar(64),
    }
    defaulted { id: i64 => Sql::Integer, = 0; }
}

table! {
    Integration = "integration", key(id), on_update(), secret(),
    required {
        code: String => Sql::Varchar(32),
        label: String => Sql::Varchar(64),
    }
    defaulted { id: i64 => Sql::Integer, = 0; }
}

table! {
    DeviceCapability = "device_capability", key(id), on_update(), secret(),
    required {
        code: String => Sql::Varchar(32),
        label: String => Sql::Varchar(64),
    }
    defaulted { id: i64 => Sql::Integer, = 0; }
}

table! {
    DeviceRole = "device_role", key(id), on_update(), secret(),
    required {
        code: String => Sql::Varchar(32),
        label: String => Sql::Varchar(64),
    }
    defaulted { id: i64 => Sql::Integer, = 0; }
}

table! {
    SensorStatus = "sensor_status", key(id), on_update(), secret(),
    required {
        code: String => Sql::Varchar(32),
        label: String => Sql::Varchar(64),
    }
    defaulted { id: i64 => Sql::Integer, = 0; }
}

table! {
    ControllerCommand = "controller_command", key(id), on_update(), secret(),
    required {
        code: String => Sql::Varchar(32),
        label: String => Sql::Varchar(64),
    }
    defaulted { id: i64 => Sql::Integer, = 0; }
}

table! {
    ChannelKind = "channel_kind", key(id), on_update(), secret(),
    required {
        code: String => Sql::Varchar(32),
        label: String => Sql::Varchar(64),
    }
    defaulted { id: i64 => Sql::Integer, = 0; }
}

table! {
    ActorSource = "actor_source", key(id), on_update(), secret(),
    required {
        code: String => Sql::Varchar(32),
        label: String => Sql::Varchar(64),
    }
    defaulted { id: i64 => Sql::Integer, = 0; }
}

table! {
    CommandOutcome = "command_outcome", key(id), on_update(), secret(),
    required {
        code: String => Sql::Varchar(32),
        label: String => Sql::Varchar(64),
    }
    defaulted { id: i64 => Sql::Integer, = 0; }
}
