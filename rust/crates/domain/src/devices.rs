//! The device list (the query of `api/routes.py`).

use std::collections::{BTreeMap, BTreeSet};

use thermoctl_auth::authz;
use thermoctl_db::models::{
    Device, DeviceCapability, DeviceCapabilityLink, DeviceHealth, Integration, Zone, ZoneDevice,
    ZoneTemperatureSource,
};
use thermoctl_db::{Query, Tx};

use crate::{Error, Principal, Result};

#[derive(Debug, Clone)]
pub struct Listed {
    pub device: Device,
    pub integration: String,
    /// Sorted.
    pub capabilities: Vec<String>,
    pub health: Option<DeviceHealth>,
    /// Names of the zones that use the device, sorted.
    pub zones: Vec<String>,
}

/// Needs `device.read`.
pub async fn list(tx: &mut Tx<'_>, principal: &Principal) -> Result<Vec<Listed>> {
    authz::require(principal, "device.read", None)?;
    let codes: BTreeMap<i64, String> = tx
        .select(Query::<DeviceCapability>::new())
        .await?
        .into_iter()
        .map(|row| (row.id, row.code))
        .collect();
    let mut capabilities: BTreeMap<i64, Vec<String>> = BTreeMap::new();
    for link in tx.select(Query::<DeviceCapabilityLink>::new()).await? {
        if let Some(code) = codes.get(&link.capability_id) {
            capabilities
                .entry(link.device_id)
                .or_default()
                .push(code.clone());
        }
    }
    let names: BTreeMap<i64, String> = tx
        .select(Query::<Zone>::new())
        .await?
        .into_iter()
        .map(|zone| (zone.id, zone.name))
        .collect();
    let mut zones: BTreeMap<i64, BTreeSet<String>> = BTreeMap::new();
    let assigned = tx.select(Query::<ZoneDevice>::new()).await?;
    let sources = tx.select(Query::<ZoneTemperatureSource>::new()).await?;
    let used = assigned
        .iter()
        .map(|row| (row.device_id, row.zone_id))
        .chain(sources.iter().map(|row| (row.device_id, row.zone_id)));
    for (device, zone) in used {
        if let Some(name) = names.get(&zone) {
            zones.entry(device).or_default().insert(name.clone());
        }
    }
    let devices = tx
        .select(
            Query::<Device>::new()
                .ascending("display_name")
                .ascending("id"),
        )
        .await?;
    let mut listed = Vec::with_capacity(devices.len());
    for device in devices {
        let integration = tx
            .get::<Integration>(device.integration_id)
            .await?
            .ok_or(Error::Internal("a device without an integration"))?
            .code;
        let mut held = capabilities.remove(&device.id).unwrap_or_default();
        held.sort();
        listed.push(Listed {
            integration,
            capabilities: held,
            health: tx
                .first(Query::<DeviceHealth>::new().eq("device_id", device.id))
                .await?,
            zones: zones
                .remove(&device.id)
                .unwrap_or_default()
                .into_iter()
                .collect(),
            device,
        });
    }
    Ok(listed)
}
