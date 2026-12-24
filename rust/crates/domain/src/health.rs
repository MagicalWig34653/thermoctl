//! The operating state a remote monitoring agent reads (`services/health_report.py`): counts,
//! times and the faults that stored state tells without guessing, no temperatures and no names
//! of devices.

use std::collections::{BTreeMap, BTreeSet};

use jiff::civil::DateTime;
use thermoctl_auth::authz;
use thermoctl_db::models::{
    CommandOutcome, Device, DeviceCommand, DeviceHealth, Integration, SensorStatus, ShadowDecision,
    Zone, ZoneDevice, ZoneState, ZoneTemperatureSource,
};
use thermoctl_db::{Query, Tx, utcnow};
use thermoctl_types::{Decimal, Rounding};

use crate::setup::setting;
use crate::time::instant;
use crate::{Error, Principal, Result};

const MEROSS_SILENT_AFTER_SECONDS: i64 = 7200;
const MAX_PER_DEVICE: usize = 128;

/// What the running process knows about the Zigbee bridge.
#[derive(Debug, Clone, Copy, Default)]
pub struct Bridge {
    pub reachable: Option<bool>,
    /// Naive UTC.
    pub down_since: Option<DateTime>,
}

#[derive(Debug, Clone)]
pub struct Fault {
    pub kind: &'static str,
    pub since: DateTime,
    pub zone: String,
}

#[derive(Debug, Clone)]
pub struct DeviceValues {
    pub device_id: String,
    pub battery_percent: Option<i64>,
    pub signal_quality: Option<i64>,
}

#[derive(Debug, Clone)]
pub struct Report {
    pub armed: bool,
    pub last_decision: Option<DateTime>,
    pub zones: i64,
    pub zones_with_heat_demand: i64,
    pub zones_without_reading: i64,
    pub zigbee_bridge: &'static str,
    pub weakest_battery_percent: Option<i64>,
    pub worst_signal_quality: Option<i64>,
    pub silent_devices: i64,
    pub per_device: Vec<DeviceValues>,
    pub open_faults: Vec<Fault>,
}

fn short(name: &str) -> String {
    name.chars().take(128).collect()
}

async fn control(tx: &mut Tx<'_>, report: &mut Report) -> Result<()> {
    let statuses: BTreeMap<i64, String> = tx
        .select(Query::<SensorStatus>::new())
        .await?
        .into_iter()
        .map(|row| (row.id, row.code))
        .collect();
    let with_source: BTreeSet<i64> = tx
        .select(Query::<ZoneTemperatureSource>::new())
        .await?
        .into_iter()
        .map(|row| row.zone_id)
        .collect();
    let zones = tx.select(Query::<Zone>::new().ascending("id")).await?;
    for zone in zones {
        let state = tx
            .first(Query::<ZoneState>::new().eq("zone_id", zone.id))
            .await?;
        let latest = tx
            .first(
                Query::<ShadowDecision>::new()
                    .eq("zone_id", zone.id)
                    .descending("decided_at")
                    .descending("id")
                    .limit(1),
            )
            .await?;
        if let Some(latest) = latest {
            report.zones_with_heat_demand += i64::from(latest.would_heat);
            report.last_decision = report.last_decision.max(Some(latest.decided_at));
        }
        let status = state
            .as_ref()
            .and_then(|state| statuses.get(&state.sensor_status_id))
            .map(String::as_str);
        if status != Some("ok") {
            report.zones_without_reading += 1;
        }
        if status == Some("veraltet")
            && with_source.contains(&zone.id)
            && let Some(measured) = state.as_ref().and_then(|state| state.measured_at)
        {
            report.open_faults.push(Fault {
                kind: "sensor_fault",
                since: measured,
                zone: short(&zone.display_name),
            });
        }
        report.zones += 1;
    }
    Ok(())
}

/// Half to even, inside 0 to 100.
fn percent(value: Decimal) -> Result<i64> {
    let rounded = value
        .quantize(0, Rounding::HalfEven)
        .and_then(|whole| whole.to_fixed(0).parse::<i64>().ok())
        .ok_or(Error::Internal("a percentage out of range"))?;
    Ok(rounded.clamp(0, 100))
}

/// Zigbee2MQTT's link quality (0 to 255) on a scale of 0 to 100. No value lies on a half.
fn signal(lqi: i64) -> i64 {
    (lqi.saturating_mul(100).saturating_add(127).div_euclid(255)).clamp(0, 100)
}

fn zigbee_address(text: &str) -> bool {
    text.strip_prefix("0x").is_some_and(|rest| {
        rest.len() == 16 && rest.bytes().all(|b| matches!(b, b'0'..=b'9' | b'a'..=b'f'))
    })
}

async fn devices(tx: &mut Tx<'_>, timeout: i64, report: &mut Report) -> Result<()> {
    let integrations: BTreeMap<i64, String> = tx
        .select(Query::<Integration>::new())
        .await?
        .into_iter()
        .map(|row| (row.id, row.code))
        .collect();
    let now = instant(utcnow())?;
    let rows = tx
        .select(
            Query::<Device>::new()
                .eq("is_enabled", true)
                .eq("is_group", false)
                .ascending("external_id")
                .ascending("id"),
        )
        .await?;
    for device in rows {
        let health = tx
            .first(Query::<DeviceHealth>::new().eq("device_id", device.id))
            .await?;
        let meross = integrations.get(&device.integration_id).map(String::as_str) == Some("meross");
        let (heard, after) = if meross {
            (device.last_seen_at, MEROSS_SILENT_AFTER_SECONDS)
        } else {
            (health.as_ref().map(|h| h.last_payload_at), timeout)
        };
        let offline = health
            .as_ref()
            .and_then(|h| h.availability.as_deref())
            .is_some_and(|a| a.to_lowercase() == "offline");
        let quiet = match heard {
            None => true,
            Some(heard) => now.duration_since(instant(heard)?).as_secs_f64() > after as f64,
        };
        report.silent_devices += i64::from(offline || quiet);
        let battery = health
            .as_ref()
            .and_then(|h| h.battery_percent)
            .map(percent)
            .transpose()?;
        let quality = health.as_ref().and_then(|h| h.link_quality).map(signal);
        if let Some(battery) = battery {
            report.weakest_battery_percent = Some(
                report
                    .weakest_battery_percent
                    .map_or(battery, |w| w.min(battery)),
            );
        }
        if let Some(quality) = quality {
            report.worst_signal_quality = Some(
                report
                    .worst_signal_quality
                    .map_or(quality, |w| w.min(quality)),
            );
        }
        if (battery.is_some() || quality.is_some())
            && zigbee_address(&device.external_id)
            && report.per_device.len() < MAX_PER_DEVICE
        {
            report.per_device.push(DeviceValues {
                device_id: device.external_id,
                battery_percent: battery,
                signal_quality: quality,
            });
        }
    }
    Ok(())
}

/// Devices whose latest sent command failed, since the first failure of that run.
async fn command_failures(tx: &mut Tx<'_>, report: &mut Report) -> Result<()> {
    let outcome = async |tx: &mut Tx<'_>, code: &str| -> Result<Option<i64>> {
        Ok(tx
            .first(Query::<CommandOutcome>::new().eq("code", code))
            .await?
            .map(|row| row.id))
    };
    let Some(failed) = outcome(tx, "failed").await? else {
        return Ok(());
    };
    let executed = outcome(tx, "executed").await?;
    let assigned: BTreeSet<i64> = tx
        .select(Query::<ZoneDevice>::new())
        .await?
        .into_iter()
        .map(|row| row.device_id)
        .collect();
    let enabled: Vec<i64> = tx
        .select(Query::<Device>::new().eq("is_enabled", true))
        .await?
        .into_iter()
        .map(|row| row.id)
        .filter(|id| assigned.contains(id))
        .collect();
    let mut first: Vec<(DateTime, i64, String)> = Vec::new();
    for device in enabled {
        let of_device = || Query::<DeviceCommand>::new().eq("device_id", device);
        let mut query = of_device().eq("outcome_id", failed);
        if let Some(executed) = executed {
            let last = tx
                .first(
                    of_device()
                        .eq("outcome_id", executed)
                        .descending("sent_at")
                        .limit(1),
                )
                .await?;
            if let Some(last) = last {
                query = query.gt("sent_at", last.sent_at);
            }
        }
        let query = query.ascending("sent_at").ascending("id").limit(1);
        if let Some(row) = tx.first(query).await? {
            first.push((row.sent_at, row.id, row.zone_name));
        }
    }
    first.sort_by_key(|(sent, id, _)| (*sent, *id));
    report
        .open_faults
        .extend(first.into_iter().map(|(since, _, zone)| Fault {
            kind: "command_failure",
            since,
            zone: short(&zone),
        }));
    Ok(())
}

/// Needs `health.read`, so that the monitoring agent needs no right on zones.
pub async fn report(tx: &mut Tx<'_>, principal: &Principal, bridge: Bridge) -> Result<Report> {
    authz::require(principal, "health.read", None)?;
    let settings = setting(tx).await?;
    let mut report = Report {
        armed: settings.control_armed,
        last_decision: None,
        zones: 0,
        zones_with_heat_demand: 0,
        zones_without_reading: 0,
        zigbee_bridge: match bridge.reachable {
            None => "unknown",
            Some(true) => "connected",
            Some(false) => "disconnected",
        },
        weakest_battery_percent: None,
        worst_signal_quality: None,
        silent_devices: 0,
        per_device: Vec::new(),
        open_faults: Vec::new(),
    };
    control(tx, &mut report).await?;
    if bridge.reachable == Some(false)
        && let Some(since) = bridge.down_since
    {
        report.open_faults.push(Fault {
            kind: "bridge_fault",
            since,
            zone: String::new(),
        });
    }
    command_failures(tx, &mut report).await?;
    devices(tx, settings.default_sensor_timeout_seconds, &mut report).await?;
    Ok(report)
}
