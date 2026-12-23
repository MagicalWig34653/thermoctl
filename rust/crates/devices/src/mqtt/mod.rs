//! The MQTT side (`integrations/mqtt/client.py`, `pairing.py`, the adapter part of
//! `app.py::_process_mqtt_message`): connection, subscriptions, the gate every publication
//! passes, and which incoming message goes where.
//!
//! A client of its own instead of a library: nothing is queued while the broker is away. A
//! switch command that cannot be sent now is refused, never delivered late.

mod client;
pub mod packet;
mod pairing;

pub(crate) use client::open;
pub use client::{
    Backoff, ClientConfig, Event, External, Handle, Message, MqttClient, Timing, Tls, gate,
};
pub use pairing::{PairingError, permit_join};

use crate::topics::{self, MessageKind};
use crate::{commands, pyjson};

/// Where one received message belongs.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum Route {
    /// One of our own command topics.
    Command,
    HealthResponse,
    /// The answer to our network map request; never a measurement.
    NetworkMap,
    Ignore,
    /// For ingestion. `bridge_reachable` is set for a readable `bridge/state`.
    Ingest {
        bridge_reachable: Option<bool>,
        /// A local device reported: it is awake and may get its display values.
        awake_device: Option<String>,
    },
}

/// The routing of `app.py`. `external`: received from the external Zigbee2MQTT;
/// `has_external`: one is configured.
pub fn route(
    topic: &str,
    payload: &[u8],
    prefix: &str,
    base: &str,
    external: bool,
    has_external: bool,
) -> Route {
    if !external && commands::is_command(topic, prefix) {
        return Route::Command;
    }
    // The devices are elsewhere: the local Zigbee2MQTT is not listened to.
    if !external && has_external {
        return Route::Ignore;
    }
    if topic == topics::health_response_topic(base) {
        return Route::HealthResponse;
    }
    let cut = topics::trim(topic, base);
    if cut.kind == MessageKind::NetworkMap {
        return Route::NetworkMap;
    }
    Route::Ingest {
        bridge_reachable: (cut.kind == MessageKind::BridgeState)
            .then(|| topics::bridge_reachable(payload))
            .flatten(),
        awake_device: cut
            .device_name
            .filter(|_| cut.kind == MessageKind::DeviceState && !external),
    }
}

pub(crate) fn permit_join_payload(seconds: u32, transaction: &str) -> String {
    pyjson::Json::object([
        ("time", pyjson::Json::Int(seconds.into())),
        ("transaction", pyjson::Json::text(transaction)),
    ])
    .dumps()
}
