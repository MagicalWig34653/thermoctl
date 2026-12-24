//! The plant's operating state: armed or dry run, the global defaults, the location of the
//! solar forecast (`domain/plant_settings.py`).

use thermoctl_auth::audit::{self, Entry};
use thermoctl_auth::authz;
use thermoctl_db::Tx;
use thermoctl_db::models::Setting;
use thermoctl_devices::parameters::{by_name, check_value};
use thermoctl_types::Decimal;

use crate::sensor_failure::validate_active_zones;
use crate::setup::setting;
use crate::{Actor, Error, Principal, Result};

/// The global defaults, in the order they are checked.
#[derive(Debug, Clone, Copy)]
pub struct Defaults {
    pub polling_interval_seconds: i64,
    pub shadow_interval_seconds: i64,
    pub default_hysteresis_k: Decimal,
    pub default_min_on_seconds: i64,
    pub default_min_off_seconds: i64,
    pub default_sensor_timeout_seconds: i64,
    pub default_window_resume_delay_seconds: i64,
    pub stuck_reading_hours: i64,
    pub measurement_retention_days: i64,
    pub shadow_decision_retention_days: i64,
    pub command_log_retention_days: i64,
    pub command_log_max_mb: i64,
    pub session_lifetime_seconds: i64,
    pub default_solar_setback_max_k: Decimal,
    pub solar_setback_lookahead_hours: i64,
    pub assumed_relay_lifetime_operations: i64,
}

fn refuse(field: &str, notice: impl Into<String>) -> Error {
    Error::invalid(field, notice)
}

/// A default that a zone can override has the bounds of the zone parameter.
fn like_parameter(field: &str, name: &str, value: Decimal) -> Result<()> {
    let description = by_name(name).ok_or(Error::Internal("an unknown parameter"))?;
    check_value(description, value).map_err(|notice| refuse(field, notice))
}

fn within(field: &str, value: i64, lower: i64, upper: i64) -> Result<()> {
    if (lower..=upper).contains(&value) {
        return Ok(());
    }
    Err(refuse(
        field,
        format!("Bitte einen Wert zwischen {lower} und {upper} angeben."),
    ))
}

impl Defaults {
    fn check(&self) -> Result<()> {
        within(
            "polling_interval_seconds",
            self.polling_interval_seconds,
            5,
            3600,
        )?;
        within(
            "shadow_interval_seconds",
            self.shadow_interval_seconds,
            5,
            3600,
        )?;
        like_parameter(
            "default_hysteresis_k",
            "hysteresis_k",
            self.default_hysteresis_k,
        )?;
        for (field, name, value) in [
            (
                "default_min_on_seconds",
                "min_on_seconds",
                self.default_min_on_seconds,
            ),
            (
                "default_min_off_seconds",
                "min_off_seconds",
                self.default_min_off_seconds,
            ),
            (
                "default_sensor_timeout_seconds",
                "sensor_timeout_seconds",
                self.default_sensor_timeout_seconds,
            ),
            (
                "default_window_resume_delay_seconds",
                "window_resume_delay_seconds",
                self.default_window_resume_delay_seconds,
            ),
        ] {
            like_parameter(field, name, value.into())?;
        }
        within("stuck_reading_hours", self.stuck_reading_hours, 1, 168)?;
        within(
            "measurement_retention_days",
            self.measurement_retention_days,
            1,
            3650,
        )?;
        within(
            "shadow_decision_retention_days",
            self.shadow_decision_retention_days,
            1,
            3650,
        )?;
        within(
            "command_log_retention_days",
            self.command_log_retention_days,
            1,
            3650,
        )?;
        within("command_log_max_mb", self.command_log_max_mb, 10, 1_048_576)?;
        within(
            "session_lifetime_seconds",
            self.session_lifetime_seconds,
            300,
            31_536_000,
        )?;
        like_parameter(
            "default_solar_setback_max_k",
            "solar_setback_max_k",
            self.default_solar_setback_max_k,
        )?;
        within(
            "solar_setback_lookahead_hours",
            self.solar_setback_lookahead_hours,
            1,
            12,
        )?;
        within(
            "assumed_relay_lifetime_operations",
            self.assumed_relay_lifetime_operations,
            1_000,
            10_000_000,
        )
    }

    fn apply(&self, row: &mut Setting) {
        row.polling_interval_seconds = self.polling_interval_seconds;
        row.shadow_interval_seconds = self.shadow_interval_seconds;
        row.default_hysteresis_k = self.default_hysteresis_k;
        row.default_min_on_seconds = self.default_min_on_seconds;
        row.default_min_off_seconds = self.default_min_off_seconds;
        row.default_sensor_timeout_seconds = self.default_sensor_timeout_seconds;
        row.default_window_resume_delay_seconds = self.default_window_resume_delay_seconds;
        row.stuck_reading_hours = self.stuck_reading_hours;
        row.measurement_retention_days = self.measurement_retention_days;
        row.shadow_decision_retention_days = self.shadow_decision_retention_days;
        row.command_log_retention_days = self.command_log_retention_days;
        row.command_log_max_mb = self.command_log_max_mb;
        row.session_lifetime_seconds = self.session_lifetime_seconds;
        row.default_solar_setback_max_k = self.default_solar_setback_max_k;
        row.solar_setback_lookahead_hours = self.solar_setback_lookahead_hours;
        row.assumed_relay_lifetime_operations = self.assumed_relay_lifetime_operations;
    }
}

async fn record(
    tx: &mut Tx<'_>,
    actor: Actor<'_>,
    action: &str,
    summary: &str,
    detail: Option<String>,
) -> Result<()> {
    audit::record(
        tx,
        Entry {
            source: actor.source,
            action,
            object_type: "setting",
            object_id: Some("1".to_owned()),
            summary: summary.to_owned(),
            user_id: Some(actor.principal.user_id),
            token_id: actor.principal.token_id,
            detail,
        },
    )
    .await?;
    Ok(())
}

/// Whoever may see the plant may read whether it switches.
pub async fn read(tx: &mut Tx<'_>, principal: &Principal) -> Result<Setting> {
    authz::require(principal, "zone.read", None)?;
    setting(tx).await
}

/// Lifts or sets the bolt the database holds. The other bolt is set when the MQTT client is
/// built and is not touched here. Returns the settings as stored.
pub async fn arm(tx: &mut Tx<'_>, actor: Actor<'_>, armed: bool, reason: &str) -> Result<Setting> {
    authz::require(actor.principal, "control.arm", None)?;
    let reason = crate::modes::strip(reason);
    if armed && reason.is_empty() {
        return Err(refuse(
            "reason",
            "Bitte kurz festhalten, worauf sich das Scharfschalten stützt.",
        ));
    }
    let before = setting(tx).await?;
    let mut row = before.clone();
    if row.control_armed == armed {
        return Ok(row);
    }
    row.control_armed = armed;
    tx.update(&before, &row).await?;
    let (action, summary) = if armed {
        (
            "arm",
            "Regelung scharf geschaltet — Sollwertausgabe erst nach Neustart freigegeben",
        )
    } else {
        ("disarm", "Regelung in den Trockenlauf zurückgenommen")
    };
    let detail = (!reason.is_empty()).then(|| reason.to_owned());
    record(tx, actor, action, summary, detail).await?;
    setting(tx).await
}

/// All global defaults at once, all checked before the first is written.
pub async fn save_defaults(
    tx: &mut Tx<'_>,
    actor: Actor<'_>,
    timezone: &str,
    defaults: &Defaults,
) -> Result<Setting> {
    authz::require(actor.principal, "setting.manage", None)?;
    let timezone = crate::modes::strip(timezone);
    if timezone.is_empty() {
        return Err(refuse("timezone", "Bitte eine Zeitzone angeben."));
    }
    defaults.check()?;
    let before = setting(tx).await?;
    let mut row = before.clone();
    defaults.apply(&mut row);
    validate_active_zones(tx, &row).await?;
    row.timezone = timezone.to_owned();
    tx.update(&before, &row).await?;
    record(tx, actor, "update", "Globale Regelvorgaben geändert", None).await?;
    setting(tx).await
}

/// A latitude or longitude; an empty text means that none is configured.
fn coordinate(field: &str, input: &str, bound: i64) -> Result<Option<Decimal>> {
    let text = crate::modes::strip(input).replace(',', ".");
    if text.is_empty() {
        return Ok(None);
    }
    let outside = || {
        refuse(
            field,
            format!("Bitte einen Wert zwischen -{bound} und {bound} angeben."),
        )
    };
    // The spellings `decimal.Decimal` reads beyond plain numbers.
    let text = text.replace('_', "");
    let special = text
        .strip_prefix(['+', '-'])
        .unwrap_or(&text)
        .to_ascii_lowercase();
    if special == "inf" || special == "infinity" {
        return Err(outside());
    }
    if special
        .strip_prefix('s')
        .unwrap_or(&special)
        .strip_prefix("nan")
        .is_some_and(|digits| digits.bytes().all(|digit| digit.is_ascii_digit()))
    {
        // Python compares the NaN with the bounds and fails with 500.
        return Err(Error::Internal("a coordinate is not a number"));
    }
    let value: Decimal = text
        .parse()
        .map_err(|_| refuse(field, "Bitte eine Zahl angeben."))?;
    if value < Decimal::from(-bound) || value > Decimal::from(bound) {
        return Err(outside());
    }
    Ok(Some(value))
}

pub async fn save_solar_location(
    tx: &mut Tx<'_>,
    actor: Actor<'_>,
    enabled: bool,
    latitude: &str,
    longitude: &str,
) -> Result<Setting> {
    authz::require(actor.principal, "setting.manage", None)?;
    let latitude = coordinate("solar_forecast_latitude", latitude, 90)?;
    let longitude = coordinate("solar_forecast_longitude", longitude, 180)?;
    let before = setting(tx).await?;
    let mut row = before.clone();
    row.solar_forecast_enabled = enabled;
    row.solar_forecast_latitude = latitude;
    row.solar_forecast_longitude = longitude;
    tx.update(&before, &row).await?;
    record(
        tx,
        actor,
        "update",
        "Standort und Schalter für die Sonnenprognose geändert",
        None,
    )
    .await?;
    setting(tx).await
}
