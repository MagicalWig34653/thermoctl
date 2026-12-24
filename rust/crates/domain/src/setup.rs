//! The settings row (`thermoctl/domain/setting_row.py`).

use jiff::tz::TimeZone;
use thermoctl_db::Tx;
use thermoctl_db::models::Setting;

use crate::{Error, Result};

pub async fn setting(tx: &mut Tx<'_>) -> Result<Setting> {
    tx.get::<Setting>(1)
        .await?
        .ok_or(Error::Internal("the settings row is missing"))
}

/// The plant's time zone. Unlike jiff, `ZoneInfo` tells upper from lower case.
pub fn time_zone(name: &str) -> Result<TimeZone> {
    const UNKNOWN: Error = Error::Internal("the configured time zone is unknown");
    let zone = TimeZone::get(name).map_err(|_| UNKNOWN)?;
    if zone.iana_name().is_some_and(|known| known != name) {
        return Err(UNKNOWN);
    }
    Ok(zone)
}
