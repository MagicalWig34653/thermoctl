//! Opens the pairing window of Zigbee2MQTT and waits for its confirmation.

use std::fmt;
use std::time::Duration;

use serde_json::Value;
use tokio::io::AsyncWriteExt;
use tokio::time::timeout;

use super::client::ClientConfig;
use super::packet::{self, AckKind, Packet};
use super::permit_join_payload;
use crate::meross::random_text;

const TIMEOUT: Duration = Duration::from_secs(10);

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum PairingError {
    Rejected,
    Unconfirmed,
}

impl fmt::Display for PairingError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(match self {
            Self::Rejected => "Zigbee2MQTT hat das Kopplungsfenster abgelehnt.",
            Self::Unconfirmed => "Zigbee2MQTT hat das Kopplungsfenster nicht bestätigt.",
        })
    }
}

impl std::error::Error for PairingError {}

/// On its own short connection to the primary broker, under a random client id: the id of the
/// main client would throw that one off. `transaction` marks our answer; the caller makes it
/// unique.
pub async fn permit_join(
    config: &ClientConfig,
    seconds: u32,
    transaction: &str,
) -> Result<(), PairingError> {
    timeout(TIMEOUT, exchange(config, seconds, transaction))
        .await
        .unwrap_or(Err(PairingError::Unconfirmed))
}

async fn exchange(
    config: &ClientConfig,
    seconds: u32,
    transaction: &str,
) -> Result<(), PairingError> {
    let lost = |_| PairingError::Unconfirmed;
    let broken = |_| PairingError::Unconfirmed;
    let base = config.base.trim_matches('/');
    let response = format!("{base}/bridge/response/permit_join");
    let own = ClientConfig {
        client_id: format!("tc{}", random_text(b"0123456789abcdef", 20)),
        ..config.clone()
    };
    let super::client::Connection {
        mut reader,
        mut write,
        ..
    } = super::client::open(&own, TIMEOUT * 6).await.map_err(lost)?;
    let subscribe = packet::subscribe(1, &response, 1).map_err(broken)?;
    write.write_all(&subscribe).await.map_err(lost)?;
    let request = packet::publish(
        &format!("{base}/bridge/request/permit_join"),
        permit_join_payload(seconds, transaction).as_bytes(),
        1,
        false,
        2,
    )
    .map_err(broken)?;
    write.write_all(&request).await.map_err(lost)?;
    write.flush().await.map_err(lost)?;
    loop {
        let Packet::Publish {
            topic,
            payload,
            qos,
            id,
            ..
        } = reader.next().await.map_err(lost)?
        else {
            continue;
        };
        if qos == 1 {
            let ack = packet::acknowledge(AckKind::PubAck, id);
            write.write_all(&ack).await.map_err(lost)?;
        }
        if topic != response {
            continue;
        }
        let Ok(value) = serde_json::from_slice::<Value>(&payload) else {
            continue;
        };
        if value.get("transaction").and_then(Value::as_str) != Some(transaction) {
            continue;
        }
        let confirmed = value.get("status").and_then(Value::as_str) == Some("ok")
            && value["data"]["time"].as_f64() == Some(seconds.into());
        let _ = write.write_all(&packet::DISCONNECT).await;
        return if confirmed {
            Ok(())
        } else {
            Err(PairingError::Rejected)
        };
    }
}
