//! The MQTT path over which Meross switches: one connection per command
//! (`integrations/meross_mqtt.py`).

use std::path::PathBuf;
use std::time::Duration;

use serde_json::Value;
use tokio::io::AsyncWriteExt;

use super::{CloudSession, MerossError, md5_hex, random_text};
use crate::mqtt::packet::{self, Packet};
use crate::mqtt::{ClientConfig, Tls, open};
use crate::publish::actuator::{MerossAnswer, MerossFault};
use crate::pyjson::{Json, python_str};
use crate::secret::Secret;

/// Meross puts its broker on the port a restrictive network is least likely to block.
pub const BROKER_PORT: u16 = 443;
pub const ANSWER_TIMEOUT: Duration = Duration::from_secs(20);
/// The namespace a socket switches under.
pub const TOGGLE_NAMESPACE: &str = "Appliance.Control.ToggleX";
const CONNECT_TIMEOUT: Duration = Duration::from_secs(10);

#[derive(Debug, Clone, PartialEq)]
pub struct Connection {
    pub domain: String,
    pub user_id: String,
    key: Secret,
    pub app_id: String,
}

impl Connection {
    pub fn build(account: &CloudSession) -> Result<Self, MerossError> {
        if account.mqtt_domain.is_empty() {
            return Err(MerossError::new("Anmeldung nannte keinen MQTT-Broker"));
        }
        // Random: two clients sharing an identifier evict each other in a loop.
        let app_id = md5_hex(&format!("API{}", random_text(b"0123456789abcdef", 32)));
        Ok(Self {
            domain: account.mqtt_domain.clone(),
            user_id: account.user_id.clone(),
            key: account.key.clone(),
            app_id,
        })
    }

    pub fn client_id(&self) -> String {
        format!("app:{}", self.app_id)
    }

    pub fn password(&self) -> Secret {
        Secret::new(md5_hex(&format!("{}{}", self.user_id, self.key.expose())))
    }

    pub fn answer_topic(&self) -> String {
        format!("/app/{}-{}/subscribe", self.user_id, self.app_id)
    }

    fn sign(&self, message_id: &str, timestamp: &str) -> String {
        md5_hex(&format!("{message_id}{}{timestamp}", self.key.expose()))
    }

    /// The signed message; the answer has to carry `message_id` back.
    pub fn message(
        &self,
        namespace: &str,
        method: &str,
        payload: Json,
        message_id: &str,
        timestamp: i64,
    ) -> String {
        Json::object([
            (
                "header",
                Json::object([
                    ("from", Json::Str(self.answer_topic())),
                    ("messageId", Json::text(message_id)),
                    ("method", Json::text(method)),
                    ("namespace", Json::text(namespace)),
                    ("payloadVersion", Json::Int(1)),
                    (
                        "sign",
                        Json::Str(self.sign(message_id, &timestamp.to_string())),
                    ),
                    ("timestamp", Json::Int(timestamp)),
                    ("triggerSrc", Json::text("Android")),
                ]),
            ),
            ("payload", payload),
        ])
        .dumps()
    }

    /// `None`: not the answer to this message. The `messageId` travels in the clear, so
    /// namespace and signature have to match as well.
    fn answer(
        &self,
        incoming: &[u8],
        namespace: &str,
        message_id: &str,
    ) -> Option<Result<MerossAnswer, MerossError>> {
        let answer: Value = serde_json::from_slice(incoming).ok()?;
        let header = answer.get("header")?.as_object()?;
        if header.get("messageId").and_then(Value::as_str) != Some(message_id) {
            return None;
        }
        if header.get("namespace").and_then(Value::as_str) != Some(namespace) {
            return Some(Err(MerossError::new(format!(
                "Antwort auf {namespace} nannte einen anderen Namespace"
            ))));
        }
        let timestamp = header
            .get("timestamp")
            .map_or_else(|| "None".to_owned(), python_str);
        let sign = self.sign(message_id, &timestamp);
        if header.get("sign").and_then(Value::as_str) != Some(sign.as_str()) {
            return Some(Err(MerossError::new(format!(
                "Antwort auf {namespace} war nicht mit dem Kontoschluessel signiert"
            ))));
        }
        let togglex = answer.get("payload").and_then(|p| p.get("togglex"));
        Some(Ok(MerossAnswer {
            method: header
                .get("method")
                .and_then(Value::as_str)
                .map(str::to_owned),
            togglex: togglex.and_then(Value::as_object).map(|t| {
                let field = |name| t.get(name).cloned().unwrap_or(Value::Null);
                (field("channel"), field("onoff"))
            }),
        }))
    }
}

/// Where the broker of a connection is reached. Tests point it at localhost.
#[derive(Debug, Clone)]
pub struct Route {
    pub port: u16,
    pub host: Option<String>,
    pub ca_cert: Option<PathBuf>,
    pub answer_timeout: Duration,
}

impl Default for Route {
    fn default() -> Self {
        Self {
            port: BROKER_PORT,
            host: None,
            ca_cert: None,
            answer_timeout: ANSWER_TIMEOUT,
        }
    }
}

fn session_fault(error: impl std::fmt::Display) -> MerossFault {
    MerossFault {
        message: error.to_string(),
        session: true,
    }
}

/// One command and its answer. A fault of the connection itself, also when it ends before the
/// answer, marks the session (Python: `MqttError`); silence and a wrong answer do not.
pub async fn send(
    connection: &Connection,
    route: &Route,
    device_uuid: &str,
    namespace: &str,
    method: &str,
    payload: Json,
) -> Result<MerossAnswer, MerossFault> {
    let message_id = md5_hex(&random_text(b"0123456789abcdefABCDEF", 16));
    let message = connection.message(
        namespace,
        method,
        payload,
        &message_id,
        jiff::Timestamp::now().as_second(),
    );
    let config = ClientConfig {
        host: route
            .host
            .clone()
            .unwrap_or_else(|| connection.domain.clone()),
        port: route.port,
        client_id: connection.client_id(),
        username: Some(connection.user_id.clone()),
        password: Some(connection.password()),
        tls: Some(Tls {
            ca_cert: route.ca_cert.clone(),
        }),
        base: String::new(),
        external: None,
        has_external: false,
        extra_subscriptions: Vec::new(),
        check_coordinator: false,
        switching_allowed: false,
    };
    let opened = tokio::time::timeout(CONNECT_TIMEOUT, open(&config, Duration::from_secs(60)))
        .await
        .map_err(session_fault)?
        .map_err(session_fault)?;
    let (mut reader, mut writer) = (opened.reader, opened.write);
    let subscribe = packet::subscribe(1, &connection.answer_topic(), 0).map_err(session_fault)?;
    let command = format!("/appliance/{device_uuid}/subscribe");
    let publish =
        packet::publish(&command, message.as_bytes(), 0, false, 0).map_err(session_fault)?;
    let exchange = async {
        writer.write_all(&subscribe).await.map_err(session_fault)?;
        writer.flush().await.map_err(session_fault)?;
        // As in Python, the command goes out only once the answer topic is subscribed.
        while !matches!(
            reader.next().await.map_err(session_fault)?,
            Packet::SubAck { .. }
        ) {}
        writer.write_all(&publish).await.map_err(session_fault)?;
        writer.flush().await.map_err(session_fault)?;
        loop {
            if let Packet::Publish { payload, .. } = reader.next().await.map_err(session_fault)?
                && let Some(answer) = connection.answer(&payload, namespace, &message_id)
            {
                return answer.map_err(|error| MerossFault {
                    message: error.message,
                    session: false,
                });
            }
        }
    };
    tokio::time::timeout(route.answer_timeout, exchange)
        .await
        .unwrap_or_else(|_| {
            Err(MerossFault {
                message: format!("Geraet {device_uuid} hat auf {namespace} nicht geantwortet"),
                session: false,
            })
        })
}
