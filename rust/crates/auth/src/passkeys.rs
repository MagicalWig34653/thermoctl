//! Registering a passkey and signing in with one (`domain/passkey.py`).
//!
//! The challenge is kept here only, is used up by the first answer whatever comes of it, and is
//! good for one of the two ceremonies. Relying party and origin come from the configuration,
//! never from the request. Every failed sign-in looks the same outside; the reason is in the
//! audit log.
//!
//! Decoding and signatures are the business of the crate `passkey_auth`.

use base64::Engine;
use base64::alphabet::URL_SAFE;
use base64::engine::DecodePaddingMode;
use base64::engine::general_purpose::{GeneralPurpose, GeneralPurposeConfig, URL_SAFE_NO_PAD};
use jiff::SignedDuration;
use passkey_auth::{
    Attachment, AuthenticationResponse, AuthenticationState, Challenge, CosePublicKey,
    CredentialId, Error as Fault, PasskeyCredential, RegistrationResponse, RegistrationState,
    Webauthn,
};
use serde_json::{Map, Value as Json, json};
use thermoctl_db::models::{PasskeyChallenge, User, UserPasskey};
use thermoctl_db::{Db, Query, Tx, utcnow};

use crate::audit::{Entry, record};
use crate::error::{Error, Result};
use crate::login::{NewSession, welcome};
use crate::secret::token_urlsafe;
use crate::sessions::Device;
use crate::text::strip;
use crate::throttle::Throttle;
use crate::transactions::run;

/// 404 without a relying party.
pub const NOT_SET_UP: &str = "Passkeys sind nicht eingerichtet.";
/// The one answer to every failed sign-in (401, `{"status": "rejected", "notice": …}`).
pub const REJECTED: &str = "Die Anmeldung war nicht erfolgreich.";

pub const CHALLENGE_TTL: SignedDuration = SignedDuration::from_mins(2);
/// Open sign-in challenges kept at once; beyond that the oldest ones go. Anyone may ask for one.
pub const MAX_OPEN_SIGN_IN_CHALLENGES: u32 = 1000;
const TIMEOUT_MS: u32 = 60_000;
/// What py_webauthn offers and accepts: ES384, EdDSA, ES256, RS256.
const ALGORITHMS: [i64; 4] = [-35, -8, -7, -257];
/// The width of `user_passkey.credential_id`.
const MAX_ID_LENGTH: usize = 255;
const MAX_LABEL_LENGTH: usize = 120;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
enum Ceremony {
    SignIn,
    Registration,
}

impl Ceremony {
    fn code(self) -> &'static str {
        match self {
            Self::SignIn => "anmeldung",
            Self::Registration => "registrierung",
        }
    }
}

/// The outcome of a registration. Commit in both cases: the challenge is used up.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum Registration {
    /// 200, `{"status": "saved", "label": …}`
    Saved { label: String },
    /// 400, `{"status": "rejected", "notice": …}`. The person is signed in and may know why.
    Rejected(String),
}

/// Why a ceremony failed, or what it proved.
type Checked<T> = std::result::Result<T, String>;

/// Set up once from the configuration.
pub struct Passkeys {
    rp_id: String,
    rp_name: String,
    origin: String,
    webauthn: Webauthn,
}

impl Passkeys {
    /// `origin` defaults to `https://<rp_id>`. Without a relying party there are no passkeys:
    /// answer [`NOT_SET_UP`] then.
    pub fn new(rp_id: &str, rp_name: &str, origin: Option<&str>) -> Result<Self> {
        if rp_id.is_empty() || rp_id.contains([':', '/']) {
            return Err(Error::Internal("the relying party has to be a host name"));
        }
        let origin = match origin {
            Some(origin) if !origin.is_empty() => origin.trim_end_matches('/').to_owned(),
            _ => format!("https://{rp_id}"),
        };
        let webauthn = Webauthn::new(rp_id, rp_name, &origin)
            .allow_es384(true)
            .require_user_verification(true)
            .strict_base64(true)
            .authenticator_attachment(Attachment::Any);
        Ok(Self {
            rp_id: rp_id.to_owned(),
            rp_name: rp_name.to_owned(),
            origin,
            webauthn,
        })
    }

    /// The arguments of `navigator.credentials.create()`.
    pub async fn begin_registration(&self, tx: &mut Tx<'_>, user: &User) -> Result<Json> {
        let existing = Query::<UserPasskey>::new().eq("user_id", user.id);
        let exclude: Vec<Json> = tx
            .select(existing)
            .await?
            .iter()
            .map(|passkey| json!({"id": passkey.credential_id, "type": "public-key"}))
            .collect();
        let algorithms = ALGORITHMS.map(|alg| json!({"type": "public-key", "alg": alg}));
        let challenge = remember(tx, Ceremony::Registration, Some(user.id)).await?;
        Ok(json!({
            "rp": {"name": self.rp_name, "id": self.rp_id},
            // The id, not the name: a renamed account keeps its passkeys.
            "user": {
                "id": URL_SAFE_NO_PAD.encode(user.id.to_string()),
                "name": user.username,
                "displayName": user.display_name,
            },
            "challenge": challenge,
            "pubKeyCredParams": algorithms,
            "timeout": TIMEOUT_MS,
            "excludeCredentials": exclude,
            "authenticatorSelection": {
                "residentKey": "required",
                "requireResidentKey": true,
                "userVerification": "required",
            },
            "attestation": "none",
        }))
    }

    /// Checks the answer of the authenticator and stores the passkey. `payload` is the body of
    /// the request, the wished label included.
    pub async fn finish_registration(
        &self,
        tx: &mut Tx<'_>,
        user: &User,
        payload: &Json,
    ) -> Result<Registration> {
        let checked = match redeem(tx, Ceremony::Registration, Some(user.id), payload).await? {
            Ok(challenge) => self.check_registration(challenge, user, payload),
            Err(reason) => Err(reason),
        };
        let credential = match checked {
            Ok(credential) => credential,
            Err(reason) => return Ok(Registration::Rejected(reason)),
        };
        let id = credential.id.to_b64url();
        let known = Query::<UserPasskey>::new().eq("credential_id", id.as_str());
        if tx.first(known).await?.is_some() {
            let reason = "Dieser Passkey ist bereits hinterlegt.".to_owned();
            return Ok(Registration::Rejected(reason));
        }
        let label = label(payload.get("label"));
        let public_key = URL_SAFE_NO_PAD.encode(credential.public_key_cose.as_bytes());
        let mut passkey = UserPasskey::new(user.id, id, public_key, label.clone());
        passkey.sign_count = i64::from(credential.counter);
        let id = tx.insert(&passkey).await?;
        let summary = format!("Passkey '{label}' hinterlegt");
        record(tx, entry("passkey.registered", id, summary, user.id)).await?;
        Ok(Registration::Saved { label })
    }

    fn check_registration(
        &self,
        challenge: Vec<u8>,
        user: &User,
        payload: &Json,
    ) -> Checked<PasskeyCredential> {
        let state = RegistrationState {
            challenge: Challenge(challenge),
            user_id: user.id.to_string().into_bytes(),
            // Checked already, against the time in the database.
            created_at: 0,
        };
        let checked = Answer::of(payload).and_then(|answer| {
            let response = RegistrationResponse {
                id: answer.id.to_owned(),
                transports: Vec::new(),
                attestation_object: answer.field("attestationObject")?.to_owned(),
                client_data_json: answer.field("clientDataJSON")?.to_owned(),
            };
            let checked = self.webauthn.finish_registration(&state, &response);
            let credential = checked.map_err(|fault| self.explain(&fault, "attestation"))?;
            let id = credential.id.to_b64url();
            if id.is_empty() || id.len() > MAX_ID_LENGTH {
                return Err("Credential ID has no usable length".to_owned());
            }
            Ok(credential)
        });
        checked.map_err(|reason| format!("Registrierung nicht bestanden: {reason}"))
    }

    /// The arguments of `navigator.credentials.get()`, for anybody. No list of keys: it would
    /// tell whether an account exists.
    pub async fn begin_sign_in(&self, db: &Db) -> Result<Json> {
        let challenge = run(db, async |tx| {
            remove_old_challenges(tx).await?;
            let challenge = remember(tx, Ceremony::SignIn, None).await?;
            let newest = Query::<PasskeyChallenge>::new()
                .eq("ceremony", Ceremony::SignIn.code())
                .descending("id")
                .limit(MAX_OPEN_SIGN_IN_CHALLENGES);
            let kept = tx.select(newest).await?;
            if kept.len() == MAX_OPEN_SIGN_IN_CHALLENGES as usize
                && let Some(oldest) = kept.last()
            {
                let beyond = Query::<PasskeyChallenge>::new()
                    .eq("ceremony", Ceremony::SignIn.code())
                    .lt("id", oldest.id);
                tx.delete_where(beyond).await?;
            }
            Ok(challenge)
        })
        .await?;
        Ok(json!({
            "challenge": challenge,
            "timeout": TIMEOUT_MS,
            "rpId": self.rp_id,
            "allowCredentials": [],
            "userVerification": "required",
        }))
    }

    /// Checks the assertion, throttled as the password, and opens a session. `None`: answer
    /// [`REJECTED`].
    ///
    /// A passkey names no account beforehand, so the attempts of an address are counted. No
    /// transaction is open during the wait.
    pub async fn sign_in(
        &self,
        db: &Db,
        throttle: &Throttle,
        payload: &Json,
        device: &Device,
    ) -> Result<Option<NewSession>> {
        let key = format!("passkey:{}", device.ip.as_deref().unwrap_or_default());
        let Ok(attempt) = throttle.attempt(&key).await else {
            return Ok(None);
        };
        let session = self.checked_sign_in(db, payload, device).await?;
        if session.is_some() {
            attempt.succeeded();
        }
        Ok(session)
    }

    async fn checked_sign_in(
        &self,
        db: &Db,
        payload: &Json,
        device: &Device,
    ) -> Result<Option<NewSession>> {
        run(db, async |tx| {
            let Ok(challenge) = redeem(tx, Ceremony::SignIn, None, payload).await? else {
                return Ok(None);
            };
            let user = match self.verify(tx, challenge, payload).await? {
                Verified::User(user) => user,
                Verified::Refused { user_id, reason } => {
                    let entry = Entry {
                        source: "web",
                        action: "login_failed",
                        object_type: "user",
                        object_id: user_id.map(|id| id.to_string()),
                        summary: "Passkey-Anmeldung fehlgeschlagen".to_owned(),
                        detail: Some(reason),
                        user_id,
                        ..Entry::default()
                    };
                    record(tx, entry).await?;
                    return Ok(None);
                }
                Verified::NoCredential => return Ok(None),
            };
            let entry = Entry {
                source: "web",
                action: "login",
                object_type: "user",
                object_id: Some(user.id.to_string()),
                summary: format!("Anmeldung als '{}' per Passkey", user.username),
                user_id: Some(user.id),
                ..Entry::default()
            };
            record(tx, entry).await?;
            welcome(tx, &user, device).await.map(Some)
        })
        .await
    }

    async fn verify(
        &self,
        tx: &mut Tx<'_>,
        challenge: Vec<u8>,
        payload: &Json,
    ) -> Result<Verified> {
        // Python's `id or rawId`: an empty `rawId` still counts as named.
        let id = payload.get("id").filter(|id| !is_empty(id));
        let Some(id) = id.or_else(|| payload.get("rawId")).and_then(Json::as_str) else {
            return Ok(Verified::NoCredential);
        };
        let query = Query::<UserPasskey>::new().eq("credential_id", id);
        let Some(passkey) = tx.first(query).await? else {
            let reason = "Unbekannter Passkey".to_owned();
            return Ok(Verified::Refused {
                user_id: None,
                reason,
            });
        };
        let refused = |reason: String| {
            Ok(Verified::Refused {
                user_id: Some(passkey.user_id),
                reason,
            })
        };
        let counter = match self.check_assertion(challenge, &passkey, payload) {
            Ok(counter) => counter,
            Err(reason) => return refused(format!("Signatur nicht bestanden: {reason}")),
        };
        // Only after the signature, as with the password: an inactive account must not answer
        // differently. Locked, so that a deactivation meanwhile is seen.
        let user = Query::<User>::new().eq("id", passkey.user_id).for_update();
        let Some(user) = tx.first(user).await?.filter(|user| user.is_active) else {
            return refused("Konto gesperrt oder gelöscht".to_owned());
        };
        let mut used = passkey.clone();
        used.sign_count = i64::from(counter);
        used.last_used_at = Some(utcnow());
        tx.update(&passkey, &used).await?;
        Ok(Verified::User(user))
    }

    /// The new counter. A counter that does not go up means that the key exists twice; an
    /// authenticator that does not count always sends 0.
    fn check_assertion(
        &self,
        challenge: Vec<u8>,
        passkey: &UserPasskey,
        payload: &Json,
    ) -> Checked<u32> {
        let decoded = |text: &str| {
            URL_SAFE_NO_PAD
                .decode(text)
                .map_err(|error| error.to_string())
        };
        let id = CredentialId(decoded(&passkey.credential_id)?);
        let public_key = CosePublicKey(decoded(&passkey.public_key)?);
        let counter = u32::try_from(passkey.sign_count).map_err(|error| error.to_string())?;
        let answer = Answer::of(payload)?;
        let response = AuthenticationResponse {
            id: answer.id.to_owned(),
            authenticator_data: answer.field("authenticatorData")?.to_owned(),
            signature: answer.field("signature")?.to_owned(),
            client_data_json: answer.field("clientDataJSON")?.to_owned(),
            user_handle: None,
        };
        let state = AuthenticationState {
            challenge: Challenge(challenge),
            // The key names the account; a missing user handle is no reason to refuse.
            allow_credentials: vec![id.clone()],
            created_at: 0,
            user_handle: None,
        };
        let stored = PasskeyCredential::new(id, public_key, counter);
        self.webauthn
            .finish_authentication(&state, &response, &stored)
            .map(|success| success.new_counter)
            .map_err(|fault| self.explain(&fault, "authentication"))
    }

    /// In the words of py_webauthn, which the audit log and the page have always shown.
    fn explain(&self, fault: &Fault, during: &str) -> String {
        match fault {
            Fault::ClientData(_) => {
                "clientDataJSON was malformed. See __cause__ for more info".to_owned()
            }
            Fault::ClientDataType { actual, .. } => {
                let expected = match during {
                    "attestation" => "ClientDataType.WEBAUTHN_CREATE",
                    _ => "ClientDataType.WEBAUTHN_GET",
                };
                format!("Unexpected client data type \"{actual}\", expected \"{expected}\"")
            }
            Fault::ChallengeMismatch => {
                "Client data challenge was not expected challenge".to_owned()
            }
            Fault::OriginMismatch { actual, .. } => format!(
                "Unexpected client data origin \"{actual}\", expected \"{}\"",
                self.origin
            ),
            Fault::RpIdHashMismatch => "Unexpected RP ID hash".to_owned(),
            Fault::UserNotPresent if during == "attestation" => {
                "User presence was required, but was not present during attestation".to_owned()
            }
            Fault::UserNotPresent => "User was not present during authentication".to_owned(),
            Fault::UserNotVerified => {
                format!("User verification is required but user was not verified during {during}")
            }
            Fault::CounterReplay { stored, new } => format!(
                "Response sign count of {new} was not greater than current count of {stored}"
            ),
            Fault::BadSignature => "Could not verify authentication signature".to_owned(),
            other => other.to_string(),
        }
    }
}

enum Verified {
    User(User),
    Refused {
        user_id: Option<i64>,
        reason: String,
    },
    /// The answer names no credential. Not worth an entry.
    NoCredential,
}

/// Python's `not value`.
fn is_empty(value: &Json) -> bool {
    match value {
        Json::Null => true,
        Json::Bool(value) => !value,
        Json::Number(value) => value.as_f64() == Some(0.0),
        Json::String(value) => value.is_empty(),
        Json::Array(value) => value.is_empty(),
        Json::Object(value) => value.is_empty(),
    }
}

fn label(wished: Option<&Json>) -> String {
    let wished = match wished {
        Some(Json::String(text)) => text.clone(),
        Some(other) if !is_empty(other) => other.to_string(),
        _ => String::new(),
    };
    match strip(&wished) {
        "" => "Passkey".to_owned(),
        label => label.chars().take(MAX_LABEL_LENGTH).collect(),
    }
}

/// The parts of a `PublicKeyCredential` that both ceremonies have.
struct Answer<'a> {
    id: &'a str,
    response: &'a Map<String, Json>,
}

impl<'a> Answer<'a> {
    fn of(payload: &'a Json) -> Checked<Self> {
        let text = |name: &str| {
            let value = payload.get(name).and_then(Json::as_str);
            value.ok_or_else(|| format!("Credential missing required {name}"))
        };
        let (id, raw_id) = (text("id")?, text("rawId")?);
        let response = payload.get("response").and_then(Json::as_object);
        let response = response.ok_or("Credential missing required response")?;
        if payload.get("type").and_then(Json::as_str) != Some("public-key") {
            return Err("Credential had unexpected type".to_owned());
        }
        if id != raw_id {
            return Err("id and raw_id were not equivalent".to_owned());
        }
        Ok(Self { id, response })
    }

    fn field(&self, name: &str) -> Checked<&'a str> {
        let value = self.response.get(name).and_then(Json::as_str);
        value.ok_or_else(|| format!("Credential response missing required {name}"))
    }
}

fn entry(action: &'static str, passkey_id: i64, summary: String, user_id: i64) -> Entry<'static> {
    Entry {
        source: "web",
        action,
        object_type: "user_passkey",
        object_id: Some(passkey_id.to_string()),
        summary,
        user_id: Some(user_id),
        ..Entry::default()
    }
}

async fn remember(tx: &mut Tx<'_>, ceremony: Ceremony, user_id: Option<i64>) -> Result<String> {
    let challenge = token_urlsafe::<32>()?;
    let mut row = PasskeyChallenge::new(challenge.clone(), ceremony.code().to_owned());
    row.user_id = user_id;
    tx.insert(&row).await?;
    Ok(challenge)
}

/// The challenge as this answer names it, only to find the row: the signature decides.
fn named_challenge(payload: &Json) -> Checked<String> {
    const EITHER: GeneralPurpose = GeneralPurpose::new(
        &URL_SAFE,
        GeneralPurposeConfig::new().with_decode_padding_mode(DecodePaddingMode::Indifferent),
    );
    let response = payload.get("response");
    let encoded = response.and_then(|response| response.get("clientDataJSON"));
    let encoded = encoded
        .and_then(Json::as_str)
        .ok_or("Die Antwort enthält keine clientDataJSON.")?;
    let data = EITHER.decode(encoded).ok();
    let data = data.and_then(|bytes| serde_json::from_slice::<Json>(&bytes).ok());
    let data = data.ok_or("clientDataJSON ist nicht lesbar.")?;
    let data = data.as_object().ok_or("clientDataJSON ist kein Objekt.")?;
    let challenge = data.get("challenge").and_then(Json::as_str);
    Ok(challenge
        .ok_or("Die Antwort enthält keine Challenge.")?
        .to_owned())
}

/// Takes the challenge an answer is for. It is gone afterwards even if it is of no use.
async fn redeem(
    tx: &mut Tx<'_>,
    ceremony: Ceremony,
    user_id: Option<i64>,
    payload: &Json,
) -> Result<Checked<Vec<u8>>> {
    let candidate = match named_challenge(payload) {
        Ok(candidate) => candidate,
        Err(reason) => return Ok(Err(reason)),
    };
    let unknown = || {
        Ok(Err(
            "Unbekannte oder bereits verbrauchte Challenge.".to_owned()
        ))
    };
    let query = Query::<PasskeyChallenge>::new().eq("challenge", candidate);
    let Some(row) = tx.first(query).await? else {
        return unknown();
    };
    // Of two answers at the same time only one deletes the row.
    if !tx.delete(&row).await? {
        return unknown();
    }
    if row.ceremony != ceremony.code() {
        return Ok(Err(format!(
            "Challenge war für '{}' ausgegeben, nicht für '{}'.",
            row.ceremony,
            ceremony.code()
        )));
    }
    if row.user_id != user_id {
        return Ok(Err(
            "Challenge war für ein anderes Konto ausgegeben.".to_owned()
        ));
    }
    if utcnow().duration_since(row.created_at) > CHALLENGE_TTL {
        return Ok(Err("Challenge ist abgelaufen.".to_owned()));
    }
    let challenge = URL_SAFE_NO_PAD.decode(&row.challenge);
    Ok(challenge.map_err(|_| "Unbekannte oder bereits verbrauchte Challenge.".to_owned()))
}

/// Removes every passkey of an account and tells how many; the caller writes the log.
pub async fn remove_all_passkeys(tx: &mut Tx<'_>, user_id: i64) -> Result<usize> {
    let query = Query::<UserPasskey>::new()
        .eq("user_id", user_id)
        .for_update();
    let passkeys = tx.select(query).await?;
    for passkey in &passkeys {
        tx.delete(passkey).await?;
    }
    Ok(passkeys.len())
}

/// Removes expired challenges and tells how many.
pub async fn remove_old_challenges(tx: &mut Tx<'_>) -> Result<u64> {
    let limit = utcnow()
        .checked_sub(CHALLENGE_TTL)
        .map_err(|_| Error::Internal("instant out of range"))?;
    let old = Query::<PasskeyChallenge>::new().lt("created_at", limit);
    Ok(tx.delete_where(old).await?)
}

/// Removes a passkey of the user's own account.
pub async fn remove_passkey(tx: &mut Tx<'_>, user: &User, passkey: &UserPasskey) -> Result<()> {
    if passkey.user_id != user.id {
        let text = "Dieser Passkey gehört einem anderen Konto.";
        return Err(Error::Refused(text.to_owned()));
    }
    tx.delete(passkey).await?;
    let summary = format!("Passkey '{}' entfernt", passkey.label);
    record(tx, entry("passkey.removed", passkey.id, summary, user.id)).await?;
    Ok(())
}
