//! Fault notices to the webhook (`integrations/notification.py`). The caller logs the notice
//! and writes the outcome into the settings row, never inside an open transaction.

use std::time::Duration;

use crate::http::{self, HttpError};
use crate::pyjson::Json;
use crate::secret::Secret;

const TIMEOUT: Duration = Duration::from_secs(10);

/// The address may itself contain a token, so it is a secret too.
#[derive(Debug, Clone)]
pub struct Webhook {
    pub url: Secret,
    pub token: Option<Secret>,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Notice {
    pub key: String,
    pub severity: String,
    pub title: String,
    pub text: String,
}

pub fn test_notice() -> Notice {
    Notice {
        key: "test".to_owned(),
        severity: "test".to_owned(),
        title: "Testmeldung von thermoctl".to_owned(),
        text: "Dies ist eine Testmeldung. Keine Störung liegt vor.".to_owned(),
    }
}

pub const NO_ADDRESS: &str = "Keine Adresse hinterlegt.";

pub fn body(notice: &Notice) -> String {
    Json::object([
        ("schluessel", Json::text(&*notice.key)),
        ("schwere", Json::text(&*notice.severity)),
        ("titel", Json::text(&*notice.title)),
        ("text", Json::text(&*notice.text)),
    ])
    .dumps()
}

/// What the operator reads: fixed German texts with a next step, so neither address, token nor
/// anything the far end sent reaches the interface.
pub fn reason(error: &HttpError) -> String {
    match error {
        HttpError::Status(code @ 300..400) => {
            format!("Die Adresse leitet weiter (Status {code}). Die direkte Adresse eintragen.")
        }
        HttpError::Status(code) => format!(
            "Die Adresse hat die Meldung abgelehnt (Status {code}). Adresse und Token prüfen."
        ),
        HttpError::Timeout => {
            "Die Adresse antwortet nicht (Zeitüberschreitung). Bitte prüfen.".to_owned()
        }
        HttpError::Certificate => {
            "Das Zertifikat der Adresse wird nicht anerkannt. Bitte prüfen.".to_owned()
        }
        HttpError::Unreachable => "Adresse nicht erreichbar. Bitte prüfen.".to_owned(),
    }
}

/// Posts the notice and returns the status. Redirects are refused.
pub async fn post(webhook: &Webhook, notice: &Notice) -> Result<u16, HttpError> {
    let mut headers = vec![("Content-Type", "application/json".to_owned())];
    if let Some(token) = &webhook.token {
        headers.push(("Authorization", format!("Bearer {}", token.expose())));
    }
    http::request(
        webhook.url.expose().to_owned(),
        headers,
        Some(body(notice).into_bytes()),
        TIMEOUT,
    )
    .await
    .map(|answer| answer.status)
}
