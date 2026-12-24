//! The Meross account's devices as rows (`meross_discovery.save_devices`): known by uuid, never
//! deleted.

use jiff::Timestamp;
use thermoctl_db::models::{
    Device, DeviceCapability, DeviceCapabilityLink, DeviceProperty, Integration,
};
use thermoctl_db::{Query, Tx};
use thermoctl_devices::meross::{CloudDevice, switches};
use thermoctl_types::Decimal;

use crate::convert::civil;
use crate::error::{AppError, Result};

const CHANNEL_COUNT: &str = "channels";

/// Carries the reported devices forward and returns how many were new.
pub async fn save_devices(
    tx: &mut Tx<'_>,
    found: &[CloudDevice],
    seen: Timestamp,
) -> Result<usize> {
    let integration = tx
        .first(Query::<Integration>::new().eq("code", "meross"))
        .await?
        .ok_or_else(|| AppError::data("integration meross is missing in the lookup table"))?;
    let capability = tx
        .first(Query::<DeviceCapability>::new().eq("code", "switch"))
        .await?;
    let seen = civil(seen);
    let mut new_devices = 0;
    for cloud in found {
        let known = tx
            .first(
                Query::<Device>::new()
                    .eq("integration_id", integration.id)
                    .eq("external_id", cloud.uuid.as_str()),
            )
            .await?;
        let model = Some(cloud.model.clone()).filter(|model| !model.is_empty());
        let device_id = match known {
            Some(before) => {
                let mut after = before.clone();
                after.display_name = cloud.name.clone();
                after.model = model;
                if cloud.online {
                    after.last_seen_at = Some(seen);
                }
                tx.update(&before, &after).await?;
                before.id
            }
            None => {
                let mut new = Device::new(integration.id, cloud.uuid.clone(), cloud.name.clone());
                new.first_seen_at = Some(seen);
                new.model = model;
                new.last_seen_at = cloud.online.then_some(seen);
                new_devices += 1;
                tx.insert(&new).await?
            }
        };
        if let Some(capability) = &capability
            && switches(&cloud.model)
        {
            let link = tx
                .first(
                    Query::<DeviceCapabilityLink>::new()
                        .eq("device_id", device_id)
                        .eq("capability_id", capability.id),
                )
                .await?;
            if link.is_none() {
                tx.insert(&DeviceCapabilityLink::new(device_id, capability.id))
                    .await?;
            }
        }
        // Without the channel count a two-gang socket would later be switched on channel 0 only.
        let channels = i64::try_from(cloud.channels)
            .map_err(|_| AppError::data("implausible channel count"))?;
        let property = tx
            .first(
                Query::<DeviceProperty>::new()
                    .eq("device_id", device_id)
                    .eq("name", CHANNEL_COUNT),
            )
            .await?;
        match property {
            Some(before) => {
                let mut after = before.clone();
                after.last_value_number = Some(Decimal::from(channels));
                after.last_value_at = Some(seen);
                tx.update(&before, &after).await?;
            }
            None => {
                let mut new = DeviceProperty::new(
                    device_id,
                    CHANNEL_COUNT.to_owned(),
                    "numeric".to_owned(),
                    true,
                    false,
                );
                new.last_value_number = Some(Decimal::from(channels));
                new.last_value_at = Some(seen);
                tx.insert(&new).await?;
            }
        }
    }
    Ok(new_devices)
}
