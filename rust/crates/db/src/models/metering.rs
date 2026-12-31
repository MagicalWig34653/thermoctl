//! `metering.py`: water meters.

use jiff::civil::{Date, DateTime};
use thermoctl_types::Decimal;

use crate::table::table;
use crate::value::Sql;

table! {
    MeterPoint = "meter_point", key(id), on_update(updated_at), secret(),
    required {
        kind: String => Sql::Varchar(32),
        name: String => Sql::Varchar(128),
    }
    defaulted {
        id: i64 => Sql::Integer, = 0;
        zone_id: Option<i64> => Sql::Integer, = None;
        cutoff_month: i64 => Sql::Integer, = 12;
        cutoff_day: i64 => Sql::Integer, = 31;
        flow_confirmed_at: Option<DateTime> => Sql::DateTime, = None;
        flow_snoozed_until: Option<DateTime> => Sql::DateTime, = None;
        created_at: DateTime => Sql::DateTime, = crate::value::utcnow();
        updated_at: DateTime => Sql::DateTime, = crate::value::utcnow();
    }
}

table! {
    Meter = "meter", key(id), on_update(), secret(),
    required {
        meter_point_id: i64 => Sql::Integer,
        source: String => Sql::Varchar(16),
        external_id: String => Sql::Varchar(64),
        installed_at: DateTime => Sql::DateTime,
        start_value: Decimal => Sql::Numeric(14, 3),
        last_value: Decimal => Sql::Numeric(14, 3),
        last_at: DateTime => Sql::DateTime,
    }
    defaulted {
        id: i64 => Sql::Integer, = 0;
        removed_at: Option<DateTime> => Sql::DateTime, = None;
        end_value: Option<Decimal> => Sql::Numeric(14, 3), = None;
        held_value: Option<Decimal> => Sql::Numeric(14, 3), = None;
        held_at: Option<DateTime> => Sql::DateTime, = None;
        reset_at: Option<DateTime> => Sql::DateTime, = None;
    }
}

table! {
    /// The row of `meter_reading`: the last accepted counter value of an hour.
    MeterReading = "meter_reading", key(id), on_update(), secret(),
    required {
        meter_id: i64 => Sql::Integer,
        hour: DateTime => Sql::DateTime,
        value: Decimal => Sql::Numeric(14, 3),
        received_at: DateTime => Sql::DateTime,
    }
    defaulted {
        id: i64 => Sql::Integer, = 0;
    }
}

table! {
    MeterDay = "meter_day", key(id), on_update(), secret(),
    required {
        meter_point_id: i64 => Sql::Integer,
        day: Date => Sql::Date,
        consumption: Decimal => Sql::Numeric(14, 3),
        estimated: bool => Sql::Boolean,
    }
    defaulted {
        id: i64 => Sql::Integer, = 0;
    }
}

table! {
    MeterMonth = "meter_month", key(id), on_update(), secret(),
    required {
        meter_point_id: i64 => Sql::Integer,
        month: Date => Sql::Date,
        consumption: Decimal => Sql::Numeric(14, 3),
        estimated: bool => Sql::Boolean,
    }
    defaulted {
        id: i64 => Sql::Integer, = 0;
        end_reading: Option<Decimal> => Sql::Numeric(14, 3), = None;
        cutoff_date: Option<Date> => Sql::Date, = None;
        cutoff_reading: Option<Decimal> => Sql::Numeric(14, 3), = None;
    }
}
