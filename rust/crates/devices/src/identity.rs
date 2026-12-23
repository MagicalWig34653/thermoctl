//! How a Zigbee2MQTT device is addressed and which stored entries no longer stand for one
//! (`domain/zigbee_identity.py`, the naming rules of `integrations/mqtt/zigbee2mqtt.py`,
//! `config.py` and `services/publishing.py`).

use std::collections::BTreeMap;
use std::fmt::Write as _;

use sha2::{Digest as _, Sha256};

pub const EXTERNAL_ID_ROOT: &str = "z2m-external/";
pub const LOCAL_ID_ESCAPE: &str = "z2m-local/";
const EXTERNAL_SUFFIX: &str = " (extern)";

pub(crate) fn hex(bytes: &[u8]) -> String {
    bytes.iter().fold(String::new(), |mut out, b| {
        let _ = write!(out, "{b:02x}");
        out
    })
}

/// Preserves exact topic names on databases that compare without case.
pub fn namespaced_device_id(prefix: &str, name: &str) -> String {
    if prefix.is_empty() {
        name.to_owned()
    } else {
        format!("{prefix}{}", hex(&Sha256::digest(name.as_bytes())))
    }
}

/// The identity of one external Zigbee2MQTT: broker address, port and base topic.
pub fn external_device_prefix(host: &str, port: u16, base_topic: &str) -> String {
    let identity = format!("{}\0{port}\0{base_topic}", host.to_lowercase());
    format!(
        "{EXTERNAL_ID_ROOT}{}/",
        hex(&Sha256::digest(identity.as_bytes()))
    )
}

/// The address a command is published to: a local device whose name looks reserved is escaped,
/// so it cannot be taken for an external one.
pub fn publish_address(external_id: &str, is_external: bool) -> String {
    if !is_external
        && (external_id.starts_with(EXTERNAL_ID_ROOT) || external_id.starts_with(LOCAL_ID_ESCAPE))
    {
        format!("{LOCAL_ID_ESCAPE}{external_id}")
    } else {
        external_id.to_owned()
    }
}

/// A stored Zigbee2MQTT device that is no group, ordered by id by the caller.
#[derive(Debug, Clone)]
pub struct StoredDevice {
    pub id: i64,
    pub external_id: String,
    pub display_name: String,
    pub is_external: bool,
    pub ieee_address: Option<String>,
}

/// Device id to what an operator should know about this entry.
pub fn identity_hints(devices: &[StoredDevice]) -> BTreeMap<i64, String> {
    let by_address: BTreeMap<(bool, &str), &StoredDevice> = devices
        .iter()
        .filter_map(|d| Some(((d.is_external, d.ieee_address.as_deref()?), d)))
        .collect();
    let mut hints = BTreeMap::new();
    for device in devices {
        let listed = by_address
            .keys()
            .any(|(external, _)| *external == device.is_external);
        let moved = device.external_id.starts_with(&format!("~{}~", device.id));
        let has_address = device
            .ieee_address
            .as_deref()
            .is_some_and(|a| !a.is_empty());
        if !listed || (has_address && !moved) {
            continue;
        }
        let name = device
            .display_name
            .strip_suffix(EXTERNAL_SUFFIX)
            .unwrap_or(&device.display_name);
        match by_address.get(&(device.is_external, name)) {
            Some(twin) if twin.id != device.id => {
                hints.insert(
                    device.id,
                    format!(
                        "Doppeleintrag: Dasselbe Gerät steht jetzt als „{}“ in der \
                         Liste. Es wird nichts automatisch zusammengeführt.",
                        twin.display_name
                    ),
                );
                hints.insert(
                    twin.id,
                    format!("Doppeleintrag mit „{}“ (alter Name).", device.display_name),
                );
            }
            _ => {
                hints.insert(
                    device.id,
                    format!(
                        "Dieser Eintrag steht nicht mehr in der Geräteliste von Zigbee2MQTT \
                         (umbenannt oder entfernt); Befehle an ihn kommen nicht an. Falls \
                         umbenannt: Das Gerät in Zigbee2MQTT einmal auf „{name}“ zurückbenennen \
                         und danach neu, dann bleiben Raum und Verlauf."
                    ),
                );
            }
        }
    }
    hints
}
