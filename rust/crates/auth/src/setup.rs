//! The first administrator (`setup.py`, `web/ui_api_auth.py`): open while there is no user, and
//! only with the one-time token from the service's log.

use jiff::SignedDuration;
use jiff::tz::TimeZone;
use thermoctl_db::models::{
    AccessGroup, GroupPermission, Permission, SensorFailureProfile, SetpointMode, Setting,
    SetupToken, User, UserAccessGroup,
};
use thermoctl_db::{DateTime, Db, Query, Tx, utcnow};

use crate::audit::{Entry, record};
use crate::error::{Error, Refusal, Result};
use crate::passwords::hash_password;
use crate::principal::UiProfile;
use crate::secret::{Password, SetupCode, hash_secret, new_secret};
use crate::text::{length, strip};
use crate::transactions::end;

/// The token is written to the log; an old log must be of no use.
pub const TOKEN_LIFETIME: SignedDuration = SignedDuration::from_hours(1);

/// 404, once the setup is over.
pub const CLOSED: &str = "Die Einrichtung ist bereits abgeschlossen.";

const BUILTIN_MODES: [(&str, &str, i64); 3] = [
    ("tag", "Tag", 0),
    ("nacht", "Nacht", 1),
    ("frostschutz", "Frostschutz", 2),
];

/// Rights no example group gets, not even the administrators (`setup.py::NEVER_PRESET`).
const NEVER_PRESET: [&str; 1] = ["meter.read"];

/// Examples, freely changeable afterwards. `None`: every permission but `NEVER_PRESET`.
const EXAMPLE_GROUPS: [(&str, Option<&[&str]>, UiProfile); 5] = [
    ("Verwaltung", None, UiProfile::Admin),
    (
        "Bedienung",
        Some(&[
            "zone.read",
            "setpoint.write",
            "override.create",
            "override.cancel",
            "token.self",
        ]),
        UiProfile::Admin,
    ),
    (
        "Nur lesen",
        Some(&["zone.read", "device.read"]),
        UiProfile::Admin,
    ),
    ("Integration", Some(&["zone.read"]), UiProfile::Admin),
    // For a flat, without any permission: which rooms is the one thing nobody can guess.
    ("Wohnung", Some(&[]), UiProfile::Tenant),
];

pub async fn setup_needed(tx: &mut Tx<'_>) -> Result<bool> {
    Ok(tx.first(Query::<User>::new().limit(1)).await?.is_none())
}

/// For the caller to write to the log, the one place where it belongs.
pub async fn create_setup_token(tx: &mut Tx<'_>) -> Result<SetupCode> {
    let plaintext = new_secret()?;
    tx.insert(&SetupToken::new(hash_secret(&plaintext))).await?;
    Ok(SetupCode::new(plaintext))
}

/// Whether a token can still be used, so that a restart does not log another (`app.py`).
pub async fn unused_setup_token_exists(tx: &mut Tx<'_>) -> Result<bool> {
    let query = Query::<SetupToken>::new()
        .is_null("consumed_at")
        .gt("created_at", oldest()?)
        .limit(1);
    Ok(tx.first(query).await?.is_some())
}

fn oldest() -> Result<DateTime> {
    utcnow()
        .checked_sub(TOKEN_LIFETIME)
        .map_err(|_| Error::Internal("instant out of range"))
}

/// The fields of the setup form.
#[derive(Debug)]
pub struct SetupRequest<'a> {
    pub username: &'a str,
    pub display_name: &'a str,
    pub password: &'a Password,
    pub timezone: &'a str,
    pub setup_token: &'a SetupCode,
}

fn refuse(status: u16, field: &'static str, detail: impl Into<String>) -> Error {
    Refusal::new(status, "", detail).field(field).into()
}

/// The exact name of a zone of the system: the lookup of `jiff` ignores case, Python's does not.
/// Not taken, unlike in Python: `right/…`, which counts leap seconds.
pub fn is_timezone(name: &str) -> bool {
    TimeZone::get(name).is_ok_and(|zone| zone.iana_name() == Some(name))
}

/// `POST /ui-api/setup`. A refusal carries no code, only the field.
pub async fn complete(db: &Db, request: SetupRequest<'_>) -> Result<()> {
    // Anybody can ask, also years after the setup: that must not take the write lock.
    let mut tx = db.begin().await?;
    let needed = setup_needed(&mut tx).await?;
    tx.rollback().await?;
    if !needed {
        return Err(Refusal::new(404, "", CLOSED).into());
    }
    let mut tx = db.begin_for_writing().await?;
    let result = run(&mut tx, request).await;
    end(tx, result, db.is_sqlite()).await
}

async fn run(tx: &mut Tx<'_>, request: SetupRequest<'_>) -> Result<()> {
    if !setup_needed(tx).await? {
        return Err(Refusal::new(404, "", CLOSED).into());
    }
    let limits = [
        ("username", request.username, 64),
        ("display_name", request.display_name, 128),
        ("timezone", request.timezone, 64),
        ("password", request.password.expose(), 1024),
        ("setup_token", request.setup_token.expose(), 256),
    ];
    for (field, value, limit) in limits {
        if length(value) > limit {
            return Err(refuse(422, field, format!("Höchstens {limit} Zeichen.")));
        }
    }
    let username = strip(request.username);
    let display_name = strip(request.display_name);
    let timezone = strip(request.timezone);
    for (field, value) in [
        ("username", username),
        ("display_name", display_name),
        ("timezone", timezone),
    ] {
        if value.is_empty() {
            return Err(refuse(422, field, "Bitte ausfüllen."));
        }
    }
    let token = hash_secret(strip(request.setup_token.expose()));
    let marker = Query::<SetupToken>::new()
        .eq("token_hash", token)
        .is_null("consumed_at")
        .gt("created_at", oldest()?)
        .for_update();
    let Some(marker) = tx.first(marker).await? else {
        tracing::warn!(
            target: "thermoctl.setup", "Einrichtung abgelehnt: Token oder Zustand nicht gültig"
        );
        let detail = "Ungueltiges, verbrauchtes oder abgelaufenes Einrichtungs-Token.";
        return Err(refuse(403, "setup_token", detail));
    };
    let password = hash_password(request.password)
        .await
        .map_err(|error| match error {
            Error::Refused(text) => refuse(422, "password", text),
            other => other,
        })?;
    if !is_timezone(timezone) {
        return Err(refuse(422, "timezone", "Diese Zeitzone ist nicht bekannt."));
    }
    let admin_id = create_plant(tx, username, display_name, password, timezone).await?;
    let mut consumed = marker.clone();
    consumed.consumed_at = Some(utcnow());
    tx.update(&marker, &consumed).await?;
    let entry = Entry {
        source: "web",
        action: "setup.completed",
        object_type: "user",
        object_id: Some(admin_id.to_string()),
        summary: "Einrichtung abgeschlossen".to_owned(),
        user_id: Some(admin_id),
        detail: Some(format!("Administrator '{username}', Zeitzone {timezone}")),
        ..Entry::default()
    };
    record(tx, entry).await?;
    tracing::info!(target: "thermoctl.setup", username, "Einrichtung abgeschlossen");
    Ok(())
}

/// Modes, example groups, the administrator and the settings.
async fn create_plant(
    tx: &mut Tx<'_>,
    username: &str,
    display_name: &str,
    password_hash: String,
    timezone: &str,
) -> Result<i64> {
    let profile = Query::<SensorFailureProfile>::new()
        .eq("name", "Notbetrieb Vorgabe")
        .ascending("id");
    let profile = tx.first(profile).await?;
    let profile = profile.ok_or(Error::Internal("default sensor failure profile missing"))?;
    let mut frost = 0;
    for (code, name, order) in BUILTIN_MODES {
        let present = Query::<SetpointMode>::new().eq("code", code);
        let id = match tx.first(present).await? {
            Some(mode) => mode.id,
            None => {
                let mut mode = SetpointMode::new(code.to_owned(), name.to_owned());
                mode.sort_order = order;
                mode.is_builtin = true;
                tx.insert(&mode).await?
            }
        };
        if code == "frostschutz" {
            frost = id;
        }
    }
    let permissions = tx.select(Query::<Permission>::new()).await?;
    let mut administrators = 0;
    for (name, codes, profile) in EXAMPLE_GROUPS {
        let mut group = AccessGroup::new(name.to_owned());
        group.is_builtin = true;
        group.ui_profile = profile.code().to_owned();
        let group_id = tx.insert(&group).await?;
        if codes.is_none() {
            administrators = group_id;
        }
        for permission in &permissions {
            let code = permission.code.as_str();
            if codes.map_or_else(
                || !NEVER_PRESET.contains(&code),
                |codes| codes.contains(&code),
            ) {
                tx.insert(&GroupPermission::new(group_id, permission.id))
                    .await?;
            }
        }
    }
    let user = User::new(username.to_owned(), display_name.to_owned(), password_hash);
    let user_id = tx.insert(&user).await?;
    tx.insert(&UserAccessGroup::new(user_id, administrators))
        .await?;
    let mut setting = Setting::new(frost);
    setting.id = 1;
    setting.timezone = timezone.to_owned();
    setting.sensor_failure_default_profile_id = Some(profile.id);
    tx.insert(&setting).await?;
    Ok(user_id)
}
