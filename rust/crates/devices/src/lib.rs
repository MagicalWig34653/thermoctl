//! Everything between the control rules and the devices: the wire formats, MQTT, the publisher
//! state machine, Meross, forecast and notifications. Python stays the reference and the only
//! process that talks to real devices.

pub mod channels;
pub mod classes;
pub mod commands;
pub mod discovery;
pub mod forecast;
pub mod http;
pub mod identity;
pub mod matter;
pub mod meross;
pub mod mqtt;
pub mod notification;
pub mod parameters;
pub mod payloads;
pub mod publish;
pub mod pyjson;
pub mod remote;
pub mod secret;
pub mod topics;
pub mod zigbee_map;
