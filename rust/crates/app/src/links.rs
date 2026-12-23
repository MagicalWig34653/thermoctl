//! The publisher's way out (`thermoctl_devices::publish::Actuator`).

use thermoctl_devices::meross::switch::{self, Connection, Route, TOGGLE_NAMESPACE};
use thermoctl_devices::mqtt::Handle;
use thermoctl_devices::publish::actuator::{
    Actuator, Link, MerossAnswer, MerossFault, Publication, SendError,
};
use thermoctl_devices::pyjson::Json;

/// The connections of one cycle. Without any handle nothing can leave.
#[derive(Default)]
pub struct Links {
    pub primary: Option<Handle>,
    /// The external Zigbee2MQTT, if one is configured.
    pub external: Option<Handle>,
    /// Signed in before the cycle's transaction opened.
    pub meross: Option<Connection>,
    pub meross_route: Route,
    /// Why the last sign-in was refused.
    pub meross_rejection: Option<String>,
    /// A command found the session refused; the caller drops it.
    pub meross_invalidated: bool,
}

impl Actuator for Links {
    fn has_primary(&self) -> bool {
        self.primary.is_some()
    }

    fn external_generation(&self) -> Option<u64> {
        self.external.as_ref().map(Handle::generation)
    }

    async fn publish(&mut self, link: Link, publication: Publication) -> Result<bool, SendError> {
        let handle = match link {
            Link::Primary => self.primary.as_ref(),
            Link::Devices => self.external.as_ref().or(self.primary.as_ref()),
        };
        let Some(handle) = handle else {
            return Ok(false);
        };
        Ok(handle
            .publish(
                &publication.topic,
                &publication.payload,
                publication.switches,
                publication.retained,
            )
            .await)
    }

    fn meross_available(&self) -> bool {
        self.meross.is_some()
    }

    fn meross_rejection(&self) -> Option<String> {
        self.meross_rejection.clone()
    }

    async fn meross_toggle(
        &mut self,
        device_uuid: &str,
        payload: Json,
    ) -> Result<MerossAnswer, MerossFault> {
        let Some(connection) = &self.meross else {
            return Err(MerossFault {
                message: "Keine gültige Meross-Sitzung vorhanden".to_owned(),
                session: false,
            });
        };
        switch::send(
            connection,
            &self.meross_route,
            device_uuid,
            TOGGLE_NAMESPACE,
            "SET",
            payload,
        )
        .await
    }

    fn invalidate_meross(&mut self) {
        self.meross_invalidated = true;
    }
}
