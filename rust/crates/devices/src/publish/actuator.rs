//! The way out: the MQTT brokers and the Meross cloud.

use crate::pyjson::Json;

/// Which broker a message goes to.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Link {
    /// Home Assistant and the local Zigbee2MQTT.
    Primary,
    /// Where the Zigbee devices are: the external Zigbee2MQTT if there is one, else primary.
    Devices,
}

/// The message did not leave. The text goes into the command log.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct SendError(pub String);

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Publication {
    pub topic: String,
    pub payload: String,
    /// The message moves something.
    pub switches: bool,
    pub retained: bool,
}

/// The answer of a socket to a command: the method of its header and, if it names them, the
/// confirmed channel and state.
#[derive(Debug, Clone, PartialEq)]
pub struct MerossAnswer {
    pub method: Option<String>,
    pub togglex: Option<(serde_json::Value, serde_json::Value)>,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct MerossFault {
    pub message: String,
    /// The broker refused the connection: the signed-in session is no good any more.
    pub session: bool,
}

pub trait Actuator {
    /// Whether there is a primary broker; without one only devices are addressed.
    fn has_primary(&self) -> bool;
    /// Counts the connections to an external Zigbee2MQTT; `None` without one.
    fn external_generation(&self) -> Option<u64>;

    /// `Ok(false)`: the client refused (not armed, not connected, not allowed).
    fn publish(
        &mut self,
        link: Link,
        publication: Publication,
    ) -> impl Future<Output = Result<bool, SendError>> + Send;

    /// `None` without a signed-in Meross session, else its last rejection is irrelevant.
    fn meross_available(&self) -> bool;
    fn meross_rejection(&self) -> Option<String>;
    fn meross_toggle(
        &mut self,
        device_uuid: &str,
        payload: Json,
    ) -> impl Future<Output = Result<MerossAnswer, MerossFault>> + Send;
    /// The next cycle signs in again.
    fn invalidate_meross(&mut self);
}
