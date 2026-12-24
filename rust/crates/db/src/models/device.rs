//! `device.py`, `measurement.py` and `control_probe.py`.

use jiff::civil::DateTime;
use thermoctl_types::Decimal;

use crate::table::table;
use crate::value::Sql;

table! {
    Device = "device", key(id), on_update(), secret(),
    required {
        integration_id: i64 => Sql::Integer,
        external_id: String => Sql::Varchar(191),
        display_name: String => Sql::Varchar(128),
    }
    defaulted {
        id: i64 => Sql::Integer, = 0;
        is_external_zigbee: bool => Sql::Boolean, = false;
        ieee_address: Option<String> => Sql::Varchar(64), = None;
        model: Option<String> => Sql::Varchar(128), = None;
        is_enabled: bool => Sql::Boolean, = true;
        is_group: bool => Sql::Boolean, = false;
        first_seen_at: Option<DateTime> => Sql::DateTime, = None;
        last_seen_at: Option<DateTime> => Sql::DateTime, = None;
    }
}

table! {
    DeviceCapabilityLink = "device_capability_link", key(device_id, capability_id), on_update(),
    secret(),
    required {
        device_id: i64 => Sql::Integer,
        capability_id: i64 => Sql::Integer,
    }
    defaulted {}
}

table! {
    ZoneDevice = "zone_device", key(id), on_update(), secret(),
    omit_null(temperature_backup_offset_k),
    required {
        zone_id: i64 => Sql::Integer,
        device_id: i64 => Sql::Integer,
        device_role_id: i64 => Sql::Integer,
    }
    defaulted {
        id: i64 => Sql::Integer, = 0;
        sort_order: i64 => Sql::Integer, = 0;
        temperature_backup_offset_k: Option<Decimal> => Sql::Numeric(4, 2), = Some(Decimal::ZERO);
        thermostat_mode: String => Sql::Varchar(16), = "controlled".to_owned();
    }
}

table! {
    ZoneTemperatureSource = "zone_temperature_source", key(id), on_update(), secret(),
    required {
        zone_id: i64 => Sql::Integer,
        device_id: i64 => Sql::Integer,
    }
    defaulted {
        id: i64 => Sql::Integer, = 0;
        sort_order: i64 => Sql::Integer, = 0;
    }
}

table! {
    ControllerBinding = "controller_binding", key(id), on_update(), secret(),
    required {
        device_id: i64 => Sql::Integer,
        action_code: String => Sql::Varchar(64),
        command_id: i64 => Sql::Integer,
    }
    defaulted {
        id: i64 => Sql::Integer, = 0;
        step_k: Option<Decimal> => Sql::Numeric(3, 1), = None;
    }
}

table! {
    DeviceProperty = "device_property", key(id), on_update(), secret(),
    required {
        device_id: i64 => Sql::Integer,
        name: String => Sql::Varchar(191),
        value_type: String => Sql::Varchar(16),
        is_readable: bool => Sql::Boolean,
        is_writable: bool => Sql::Boolean,
    }
    defaulted {
        id: i64 => Sql::Integer, = 0;
        unit: Option<String> => Sql::Varchar(32), = None;
        min_value: Option<Decimal> => Sql::Numeric(12, 4), = None;
        max_value: Option<Decimal> => Sql::Numeric(12, 4), = None;
        last_value_text: Option<String> => Sql::Varchar(191), = None;
        last_value_number: Option<Decimal> => Sql::Numeric(12, 4), = None;
        last_value_at: Option<DateTime> => Sql::DateTime, = None;
    }
}

table! {
    DevicePropertyValue = "device_property_value", key(id), on_update(), secret(),
    required {
        property_id: i64 => Sql::Integer,
        value: String => Sql::Varchar(191),
    }
    defaulted {
        id: i64 => Sql::Integer, = 0;
        sort_order: i64 => Sql::Integer, = 0;
    }
}

table! {
    ControllerChannel = "controller_channel", key(id), on_update(), secret(),
    required {
        device_id: i64 => Sql::Integer,
        property_name: String => Sql::Varchar(191),
        direction: String => Sql::Varchar(8),
        kind_id: i64 => Sql::Integer,
    }
    defaulted {
        id: i64 => Sql::Integer, = 0;
        zone_id: Option<i64> => Sql::Integer, = None;
        source_device_id: Option<i64> => Sql::Integer, = None;
        fixed_text: Option<String> => Sql::Varchar(191), = None;
        fixed_number: Option<Decimal> => Sql::Numeric(12, 4), = None;
    }
}

table! {
    /// Exactly one of `value_numeric` and `value_text` is set.
    Measurement = "measurement", key(id), on_update(), secret(),
    required {
        device_id: i64 => Sql::Integer,
        capability_id: i64 => Sql::Integer,
        measured_at: DateTime => Sql::DateTime,
        received_at: DateTime => Sql::DateTime,
    }
    defaulted {
        id: i64 => Sql::Integer, = 0;
        value_numeric: Option<Decimal> => Sql::Numeric(12, 3), = None;
        value_text: Option<String> => Sql::Varchar(32), = None;
    }
}

table! {
    DeviceHealth = "device_health", key(device_id), on_update(), secret(),
    required {
        device_id: i64 => Sql::Integer,
        last_payload_at: DateTime => Sql::DateTime,
        payload_count: i64 => Sql::Integer,
    }
    defaulted {
        link_quality: Option<i64> => Sql::Integer, = None;
        battery_percent: Option<Decimal> => Sql::Numeric(5, 2), = None;
        availability: Option<String> => Sql::Varchar(16), = None;
    }
}

table! {
    ControlProbe = "control_probe", key(id), on_update(), secret(),
    required {
        started_at: DateTime => Sql::DateTime,
        ends_at: DateTime => Sql::DateTime,
        person: String => Sql::Varchar(255),
        grant_id: String => Sql::Varchar(32),
    }
    defaulted {
        id: i64 => Sql::Integer, = 0;
        device_id: Option<i64> => Sql::Integer, = None;
        zone_id: Option<i64> => Sql::Integer, = None;
        switch_outcome: Option<String> => Sql::Varchar(16), = None;
        returned_at: Option<DateTime> => Sql::DateTime, = None;
        returned_heating: Option<bool> => Sql::Boolean, = None;
    }
}
