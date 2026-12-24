//! Pre-selected grants for a new token (`domain/token_presets.py`): a starting point, not a
//! level of permission.

use std::collections::BTreeSet;

use crate::principal::Grant;

pub struct Preset {
    pub name: &'static str,
    pub codes: &'static [&'static str],
    /// Also selects grants held for single zones; the others select plant-wide ones only.
    pub room_bound: bool,
}

pub const PRESETS: [Preset; 3] = [
    Preset {
        name: "read_only",
        codes: &["audit.read", "device.read", "zone.read"],
        room_bound: false,
    },
    Preset {
        name: "read_write",
        codes: &[
            "audit.read",
            "control.disarm",
            "device.read",
            "override.cancel",
            "override.create",
            "schedule.manage",
            "setting.manage",
            "vacation.manage",
            "zone.manage",
            "zone.read",
        ],
        room_bound: false,
    },
    Preset {
        name: "tenant",
        codes: &[
            "device.read",
            "override.cancel",
            "override.create",
            "schedule.manage",
            "vacation.manage",
            "zone.read",
        ],
        room_bound: true,
    },
];

pub fn preset(name: &str) -> Option<&'static Preset> {
    PRESETS.iter().find(|preset| preset.name == name)
}

impl Preset {
    /// The held grants this preset selects.
    pub fn grants(&self, held: &BTreeSet<Grant>) -> BTreeSet<Grant> {
        held.iter()
            .filter(|(code, zone)| {
                self.codes.contains(&code.as_str()) && (zone.is_none() || self.room_bound)
            })
            .cloned()
            .collect()
    }
}
