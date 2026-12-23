//! Everything between the control rules and the devices: the wire formats, MQTT, the publisher
//! state machine, Meross, forecast and notifications. Python stays the reference and the only
//! process that talks to real devices.

pub mod commands;
pub mod discovery;
pub mod identity;
pub mod parameters;
pub mod pyjson;
pub mod topics;
