//! People, access and the own account, as the web interface offers them
//! (`web/ui_api_access.py`): who may ask for what, on top of [`crate::administration`].
//!
//! Every function takes a signed-in request; [`crate::csrf`] has to have passed. End with
//! [`SignedIn::finish`]. A refusal is [`Error::Denied`] with the status, code and field of the
//! interface.
//!
//! Token and kiosk access are not reachable with a token: there is no other way in than a
//! session.

use std::collections::{BTreeMap, BTreeSet};

use jiff::SignedDuration;
use thermoctl_db::models::{
    AccessGroup, ApiToken, ApiTokenPermission, Permission, Session, User, UserPasskey, Zone,
};
use thermoctl_db::{DateTime, Query, Tx, utcnow};

use crate::administration::{self as admin, Actor, COLLISION, NewUser};
use crate::audit::{Entry, record};
use crate::authz::{assigned_grants, group_ids, has_permission, permission_codes};
use crate::error::{Error, Refusal, Result, is_collision};
use crate::oauth::revoke_access_token;
use crate::passkeys::remove_passkey;
use crate::passwords::verify_password;
use crate::presets::preset;
use crate::principal::{Grant, Principal, UiProfile};
use crate::secret::{Password, Token};
use crate::sessions::{SignedIn, revoke_all_sessions};
use crate::text::{length, strip};
use crate::throttle::Throttle;
use crate::tokens::{insert_grants, issue_token};

const MAX_VALID_DAYS: i64 = 3650;
const MAX_PASSWORD: usize = 1024;
const MAX_CODE: usize = 64;

fn refuse(status: u16, code: &'static str, detail: &str) -> Error {
    Refusal::new(status, code, detail).into()
}

fn invalid(field: &'static str, code: &'static str, detail: &str) -> Error {
    Refusal::new(422, code, detail).field(field).into()
}

/// The limits of the request schema.
fn within(texts: &[(&str, usize)]) -> Result<()> {
    if texts.iter().any(|(text, limit)| length(text) > *limit) {
        return Err(refuse(422, "validation", "Die Eingabe ist ungültig."));
    }
    Ok(())
}

fn need(principal: &Principal, code: &str) -> Result<()> {
    if has_permission(principal, code, None) {
        Ok(())
    } else {
        Err(refuse(403, "forbidden", "Dafür fehlt die Berechtigung."))
    }
}

fn actor(principal: &Principal) -> Actor<'static> {
    Actor {
        user_id: Some(principal.user_id),
        source: "web",
    }
}

/// A collision with somebody else's change in the words of the administration.
fn settle<T>(sqlite: bool, result: Result<T>) -> Result<T> {
    result.map_err(|error| match error {
        Error::Db(error) if is_collision(&error, sqlite) => {
            tracing::warn!(
                target: "thermoctl.administration", fehler = %error,
                "Gleichzeitige Verwaltungsänderung abgewiesen"
            );
            refuse(409, "concurrent_change", COLLISION)
        }
        Error::ConcurrentChange => refuse(409, "concurrent_change", COLLISION),
        other => other,
    })
}

/// An administration rule that said no, as `code`.
fn as_refusal(code: &'static str, field: Option<&'static str>) -> impl Fn(Error) -> Error {
    move |error| match error {
        Error::Refused(text) => {
            let refusal = Refusal::new(409, code, text);
            field
                .map_or(refusal.clone(), |field| refusal.field(field))
                .into()
        }
        other => other,
    }
}

fn too_short(field: &'static str) -> impl Fn(Error) -> Error {
    move |error| match error {
        Error::Refused(text) if text.starts_with("Das Passwort muss") => {
            invalid(field, "password_too_short", &text)
        }
        other => other,
    }
}

async fn user_or_404(tx: &mut Tx<'_>, user_id: i64) -> Result<User> {
    let user = tx.get::<User>(user_id).await?;
    user.ok_or_else(|| refuse(404, "not_found", "Benutzer nicht gefunden."))
}

async fn group_or_404(tx: &mut Tx<'_>, group_id: i64) -> Result<AccessGroup> {
    let group = tx.get::<AccessGroup>(group_id).await?;
    group.ok_or_else(|| refuse(404, "not_found", "Gruppe nicht gefunden."))
}

async fn known_group(tx: &mut Tx<'_>, group_id: Option<i64>) -> Result<()> {
    if let Some(id) = group_id
        && tx.get::<AccessGroup>(id).await?.is_none()
    {
        return Err(invalid(
            "group_id",
            "unknown_group",
            "Die Gruppe gibt es nicht.",
        ));
    }
    Ok(())
}

async fn group_grants(tx: &mut Tx<'_>, group_id: i64) -> Result<BTreeSet<Grant>> {
    let codes = permission_codes(tx).await?;
    let query =
        Query::<thermoctl_db::models::GroupPermission>::new().eq("access_group_id", group_id);
    let entries = tx.select(query).await?.into_iter();
    Ok(entries
        .filter_map(|entry| Some((codes.get(&entry.permission_id)?.clone(), entry.zone_id)))
        .collect())
}

/// Nobody administers their own account here.
fn not_self(principal: &Principal, user: &User, what: &str) -> Result<()> {
    if user.id == principal.user_id {
        let detail =
            format!("Das eigene Konto lässt sich hier nicht {what}; das macht eine andere Person.");
        return Err(refuse(409, "own_account", &detail));
    }
    Ok(())
}

/// Nobody hands out or takes over more than they hold: `user.manage` would otherwise be a way to
/// become a stronger account, and `group.manage` a way to more permissions. The one person who
/// holds `user.manage` is exempt: there is nobody to protect from them.
async fn within_own_rights(
    tx: &mut Tx<'_>,
    principal: &Principal,
    wanted: &BTreeSet<Grant>,
) -> Result<()> {
    admin::lock_guarded_permissions(tx).await?;
    if admin::is_sole_holder(tx, principal.user_id, admin::ADMIN_PERMISSION).await? {
        return Ok(());
    }
    let mut missing: Vec<&str> = wanted
        .iter()
        .filter(|(code, zone_id)| !has_permission(principal, code, *zone_id))
        .map(|(code, _)| code.as_str())
        .collect();
    missing.sort_unstable();
    missing.dedup();
    if missing.is_empty() {
        return Ok(());
    }
    let detail = format!(
        "Das geht über die eigenen Rechte hinaus ({}).",
        missing.join(", ")
    );
    Err(refuse(403, "beyond_own_rights", &detail))
}

/// Who holds what before a change.
type Holders = [BTreeSet<i64>; 2];

async fn holders(tx: &mut Tx<'_>) -> Result<Holders> {
    let [one, other] = admin::GUARDED_PERMISSIONS;
    Ok([
        admin::holders_of(tx, one).await?,
        admin::holders_of(tx, other).await?,
    ])
}

/// Taking an administration permission from others must not make the actor the only holder: the
/// exemption of [`within_own_rights`] would then apply to them. An error here undoes the change.
async fn no_self_made_sole_holder(
    tx: &mut Tx<'_>,
    principal: &Principal,
    before: &Holders,
) -> Result<()> {
    let alone = BTreeSet::from([principal.user_id]);
    for (before, after) in before.iter().zip(holders(tx).await?) {
        if after == alone && *before != alone {
            return Err(refuse(
                409,
                "sole_holder",
                "Danach wären Sie die einzige Person mit diesem Verwaltungsrecht.",
            ));
        }
    }
    Ok(())
}

// --- users ---

#[derive(Debug)]
pub struct AccountRequest<'a> {
    pub username: &'a str,
    pub display_name: &'a str,
    pub password: &'a Password,
    pub group_id: Option<i64>,
}

/// `POST /access/users`. A dashboard template is applied by the caller, in the same
/// transaction, after it has checked that the template exists.
pub async fn create_account(signed_in: &mut SignedIn, new: AccountRequest<'_>) -> Result<User> {
    let sqlite = signed_in.sqlite();
    let (tx, principal) = (&mut signed_in.tx, &signed_in.principal);
    let result = async {
        within(&[
            (new.username, 64),
            (new.display_name, 128),
            (new.password.expose(), MAX_PASSWORD),
        ])?;
        need(principal, admin::ADMIN_PERMISSION)?;
        if strip(new.username).is_empty() {
            let detail = "Der Benutzername darf nicht leer sein.";
            return Err(invalid("username", "invalid_username", detail));
        }
        known_group(tx, new.group_id).await?;
        if let Some(group_id) = new.group_id {
            let wanted = group_grants(tx, group_id).await?;
            within_own_rights(tx, principal, &wanted).await?;
        }
        let groups: Vec<i64> = new.group_id.into_iter().collect();
        let user = NewUser {
            username: new.username,
            display_name: new.display_name,
            password: new.password,
            group_ids: &groups,
        };
        admin::create_user(tx, user, actor(principal))
            .await
            .map_err(too_short("password"))
            .map_err(as_refusal("username_taken", Some("username")))
    }
    .await;
    settle(sqlite, result)
}

/// `PUT /access/users/{id}/active`
pub async fn set_active(signed_in: &mut SignedIn, user_id: i64, active: bool) -> Result<User> {
    let sqlite = signed_in.sqlite();
    let (tx, principal) = (&mut signed_in.tx, &signed_in.principal);
    let result = async {
        need(principal, admin::ADMIN_PERMISSION)?;
        let user = user_or_404(tx, user_id).await?;
        if !active {
            not_self(principal, &user, "deaktivieren")?;
        }
        let held = assigned_grants(tx, user.id).await?;
        within_own_rights(tx, principal, &held).await?;
        admin::set_user_active(tx, &user, active, actor(principal))
            .await
            .map_err(as_refusal("last_administrator", None))?;
        user_or_404(tx, user_id).await
    }
    .await;
    settle(sqlite, result)
}

/// `PUT /access/users/{id}/group`
pub async fn set_group_of_user(
    signed_in: &mut SignedIn,
    user_id: i64,
    group_id: Option<i64>,
) -> Result<()> {
    let sqlite = signed_in.sqlite();
    let (tx, principal) = (&mut signed_in.tx, &signed_in.principal);
    let result = async {
        need(principal, admin::ADMIN_PERMISSION)?;
        let user = user_or_404(tx, user_id).await?;
        not_self(principal, &user, "umgruppieren")?;
        known_group(tx, group_id).await?;
        // What the account holds now counts too, and before the change.
        let held = assigned_grants(tx, user.id).await?;
        within_own_rights(tx, principal, &held).await?;
        if let Some(group_id) = group_id {
            let wanted = group_grants(tx, group_id).await?;
            within_own_rights(tx, principal, &wanted).await?;
        }
        admin::lock_guarded_permissions(tx).await?;
        let before = holders(tx).await?;
        admin::set_user_group(tx, &user, group_id, actor(principal))
            .await
            .map_err(as_refusal("last_administrator", None))?;
        no_self_made_sole_holder(tx, principal, &before).await
    }
    .await;
    settle(sqlite, result)
}

/// `PUT /access/users/{id}/password`: somebody else's. Every session of that account ends.
pub async fn set_user_password(
    signed_in: &mut SignedIn,
    user_id: i64,
    password: &Password,
) -> Result<()> {
    let sqlite = signed_in.sqlite();
    let (tx, principal) = (&mut signed_in.tx, &signed_in.principal);
    let result = async {
        within(&[(password.expose(), MAX_PASSWORD)])?;
        need(principal, admin::ADMIN_PERMISSION)?;
        let user = user_or_404(tx, user_id).await?;
        if user.id == principal.user_id {
            return Err(refuse(
                409,
                "own_account",
                "Das eigene Passwort ändern Sie unter Konto (mit dem bisherigen Passwort).",
            ));
        }
        let held = assigned_grants(tx, user.id).await?;
        within_own_rights(tx, principal, &held).await?;
        admin::set_password(tx, &user, password, None, actor(principal))
            .await
            .map_err(too_short("password"))
    }
    .await;
    settle(sqlite, result)
}

// --- groups ---

/// Stricter than [`UiProfile::parse`]: a typing mistake must not turn into the wider interface.
fn profile(code: &str) -> Result<UiProfile> {
    [UiProfile::Admin, UiProfile::Tenant]
        .into_iter()
        .find(|profile| profile.code() == code)
        .ok_or_else(|| invalid("ui_profile", "unknown_ui_profile", "Unbekannte Oberfläche."))
}

/// `POST /access/groups`
pub async fn create_access_group(
    signed_in: &mut SignedIn,
    name: &str,
    description: Option<&str>,
    ui_profile: &str,
) -> Result<AccessGroup> {
    let sqlite = signed_in.sqlite();
    let (tx, principal) = (&mut signed_in.tx, &signed_in.principal);
    let result = async {
        within(&[(name, 64), (description.unwrap_or_default(), 255)])?;
        need(principal, admin::GROUP_PERMISSION)?;
        let profile = profile(ui_profile)?;
        if strip(name).is_empty() {
            let detail = "Der Gruppenname darf nicht leer sein.";
            return Err(invalid("name", "invalid_name", detail));
        }
        let description = description.filter(|text| !text.is_empty());
        admin::create_group(tx, name, description, profile, actor(principal))
            .await
            .map_err(as_refusal("name_taken", Some("name")))
    }
    .await;
    settle(sqlite, result)
}

/// `PUT /access/groups/{id}/ui-profile`
pub async fn set_ui_profile(
    signed_in: &mut SignedIn,
    group_id: i64,
    ui_profile: &str,
) -> Result<()> {
    let sqlite = signed_in.sqlite();
    let (tx, principal) = (&mut signed_in.tx, &signed_in.principal);
    let result = async {
        need(principal, admin::GROUP_PERMISSION)?;
        let group = group_or_404(tx, group_id).await?;
        let profile = profile(ui_profile)?;
        admin::set_group_ui_profile(tx, &group, profile, actor(principal)).await
    }
    .await;
    settle(sqlite, result)
}

/// `DELETE /access/groups/{id}`
pub async fn remove_group(signed_in: &mut SignedIn, group_id: i64) -> Result<()> {
    let sqlite = signed_in.sqlite();
    let (tx, principal) = (&mut signed_in.tx, &signed_in.principal);
    let result = async {
        need(principal, admin::GROUP_PERMISSION)?;
        let group = group_or_404(tx, group_id).await?;
        admin::lock_guarded_permissions(tx).await?;
        let before = holders(tx).await?;
        let code = if group.is_builtin {
            "builtin_group"
        } else {
            "last_administrator"
        };
        admin::delete_group(tx, &group, actor(principal))
            .await
            .map_err(as_refusal(code, None))?;
        no_self_made_sole_holder(tx, principal, &before).await
    }
    .await;
    settle(sqlite, result)
}

/// The permissions of one's own group do not grow through the administration, unless there is
/// only one person who administers groups.
async fn no_self_grant(
    tx: &mut Tx<'_>,
    principal: &Principal,
    group: &AccessGroup,
    wanted: &BTreeSet<Grant>,
) -> Result<()> {
    if !group_ids(tx, principal.user_id).await?.contains(&group.id) {
        return Ok(());
    }
    if wanted.is_subset(&group_grants(tx, group.id).await?) {
        return Ok(());
    }
    let holding = admin::holders_of(tx, admin::GROUP_PERMISSION).await?;
    let mut active = 0;
    for id in holding {
        active += usize::from(tx.get::<User>(id).await?.is_some_and(|user| user.is_active));
    }
    if active == 1 {
        return Ok(());
    }
    Err(refuse(
        409,
        "own_group",
        "Der eigenen Gruppe lassen sich hier keine Rechte hinzufügen; das macht eine andere \
         Person.",
    ))
}

/// `PUT /access/groups/{id}/permissions`: the **whole** wanted state of the group.
pub async fn set_permissions(
    signed_in: &mut SignedIn,
    group_id: i64,
    permissions: &[Grant],
) -> Result<()> {
    let sqlite = signed_in.sqlite();
    let (tx, principal) = (&mut signed_in.tx, &signed_in.principal);
    let result = async {
        for (code, _) in permissions {
            within(&[(code, MAX_CODE)])?;
        }
        need(principal, admin::GROUP_PERMISSION)?;
        let group = group_or_404(tx, group_id).await?;
        let known: BTreeMap<String, bool> = tx
            .select(Query::<Permission>::new())
            .await?
            .into_iter()
            .map(|p| (p.code, p.is_zone_scoped))
            .collect();
        let zones: BTreeSet<i64> = zone_names(tx).await?.into_keys().collect();
        let mut wanted = BTreeSet::new();
        for (code, zone_id) in permissions {
            let Some(zone_scoped) = known.get(code) else {
                let detail = "Dieses Recht gibt es nicht.";
                return Err(invalid("permissions", "unknown_permission", detail));
            };
            if zone_id.is_some_and(|id| !zone_scoped || !zones.contains(&id)) {
                let detail = "Dieses Recht lässt sich so nicht einschränken.";
                return Err(invalid("permissions", "invalid_scope", detail));
            }
            wanted.insert((code.clone(), *zone_id));
        }
        let present = group_grants(tx, group.id).await?;
        let added = wanted.difference(&present).cloned().collect();
        within_own_rights(tx, principal, &added).await?;
        no_self_grant(tx, principal, &group, &wanted).await?;
        admin::lock_guarded_permissions(tx).await?;
        let before = holders(tx).await?;
        admin::set_group_permissions(tx, &group, &wanted, actor(principal))
            .await
            .map_err(as_refusal("last_administrator", None))?;
        no_self_made_sole_holder(tx, principal, &before).await
    }
    .await;
    settle(sqlite, result)
}

// --- tokens ---

async fn zone_names(tx: &mut Tx<'_>) -> Result<BTreeMap<i64, String>> {
    let zones = tx.select(Query::<Zone>::new()).await?.into_iter();
    Ok(zones.map(|zone| (zone.id, zone.display_name)).collect())
}

/// Python's `datetime.isoformat()` of the stored UTC time.
fn utc_iso(at: DateTime) -> String {
    let micros = at.subsec_nanosecond() / 1000;
    let fraction = if micros == 0 {
        String::new()
    } else {
        format!(".{micros:06}")
    };
    format!("{}{fraction}+00:00", at.strftime("%Y-%m-%dT%H:%M:%S"))
}

fn expiry(valid_days: Option<i64>) -> Result<Option<DateTime>> {
    valid_days
        .map(|days| {
            utcnow()
                .checked_add(SignedDuration::from_hours(days * 24))
                .map_err(|_| Error::Internal("expiry out of range"))
        })
        .transpose()
}

fn valid_days(days: Option<i64>) -> Result<()> {
    if days.is_some_and(|days| !(1..=MAX_VALID_DAYS).contains(&days)) {
        return Err(refuse(422, "validation", "Die Eingabe ist ungültig."));
    }
    Ok(())
}

/// The grants a new or changed token is to carry, as `code` or `code:zone`. `None` if one of
/// them does not exist, not there, or is not the person's to give: the answer must not say which.
async fn token_selection(
    tx: &mut Tx<'_>,
    principal: &Principal,
    selected: &[String],
) -> Result<Option<Vec<Grant>>> {
    let known: BTreeMap<String, bool> = tx
        .select(Query::<Permission>::new())
        .await?
        .into_iter()
        .map(|p| (p.code, p.is_zone_scoped))
        .collect();
    let zones = zone_names(tx).await?;
    let mut grants: Vec<Grant> = Vec::new();
    let mut seen = BTreeSet::new();
    for raw in selected {
        if !seen.insert(raw) {
            continue;
        }
        let (code, zone_id) = match raw.split_once(':') {
            None => (raw.as_str(), None),
            Some((code, zone)) => match strip(zone).parse::<i64>() {
                Ok(zone) => (code, Some(zone)),
                // Python's `int()` fails here, and the request with it.
                Err(_) => return Err(Error::Internal("malformed permission")),
            },
        };
        let allowed = known.get(code).is_some_and(|zone_scoped| {
            zone_id.is_none_or(|id| *zone_scoped && zones.contains_key(&id))
        });
        if !allowed || !has_permission(principal, code, zone_id) {
            return Ok(None);
        }
        grants.push((code.to_owned(), zone_id));
    }
    Ok(Some(grants))
}

fn grant_strings(grants: &[Grant]) -> Vec<String> {
    let text = |(code, zone_id): &Grant| {
        zone_id.map_or_else(|| code.clone(), |zone_id| format!("{code}:{zone_id}"))
    };
    grants.iter().map(text).collect()
}

fn label((code, zone_id): &Grant) -> String {
    zone_id.map_or_else(|| code.clone(), |zone_id| format!("{code}@{zone_id}"))
}

fn by_code_and_zone(grant: &Grant) -> (String, i64) {
    (grant.0.clone(), grant.1.unwrap_or(0))
}

fn grants_text(grants: &[Grant]) -> String {
    let mut grants = grants.to_vec();
    grants.sort_by_key(by_code_and_zone);
    let labels: Vec<String> = grants.iter().map(label).collect();
    if labels.is_empty() {
        "-".to_owned()
    } else {
        labels.join(", ")
    }
}

fn not_held() -> Error {
    refuse(
        403,
        "permission_not_held",
        "Ein gewähltes Recht fehlt Ihnen.",
    )
}

fn own_token_missing() -> Error {
    refuse(404, "not_found", "Token nicht gefunden.")
}

async fn own_token(tx: &mut Tx<'_>, principal: &Principal, token_id: i64) -> Result<ApiToken> {
    let token = tx.get::<ApiToken>(token_id).await?;
    // Somebody else's tokens are not there, rather than forbidden.
    token
        .filter(|t| t.user_id == principal.user_id && !t.is_kiosk)
        .ok_or_else(own_token_missing)
}

async fn owner(tx: &mut Tx<'_>, principal: &Principal) -> Result<User> {
    let user = tx.get::<User>(principal.user_id).await?;
    user.ok_or(Error::NotSignedIn)
}

#[derive(Debug)]
pub struct TokenRequest<'a> {
    pub name: &'a str,
    pub valid_days: Option<i64>,
    /// Either these or a preset.
    pub permissions: Option<&'a [Grant]>,
    pub preset: Option<&'a str>,
}

/// A new token. The plaintext is in this value and nowhere else.
#[derive(Debug)]
pub struct Issued {
    pub token: ApiToken,
    pub plaintext: Token,
    pub grants: Vec<Grant>,
}

/// `POST /access/tokens`
pub async fn issue_own_token(signed_in: &mut SignedIn, new: TokenRequest<'_>) -> Result<Issued> {
    let sqlite = signed_in.sqlite();
    let (tx, principal) = (&mut signed_in.tx, &signed_in.principal);
    let result = async {
        within(&[(new.name, 128)])?;
        for (code, _) in new.permissions.unwrap_or_default() {
            within(&[(code, MAX_CODE)])?;
        }
        valid_days(new.valid_days)?;
        need(principal, "token.self")?;
        let owner = owner(tx, principal).await?;
        if strip(new.name).is_empty() {
            let detail =
                "Das Token braucht einen Namen, sonst ist es später nicht auseinanderzuhalten.";
            return Err(invalid("name", "invalid_name", detail));
        }
        let selected = if let Some(permissions) = new.permissions {
            grant_strings(permissions)
        } else if let Some(name) = new.preset {
            let chosen = preset(name)
                .ok_or_else(|| invalid("preset", "unknown_preset", "Unbekannte Vorlage."))?;
            let mut grants: Vec<Grant> = chosen.grants(&principal.grants).into_iter().collect();
            grants.sort_by_key(by_code_and_zone);
            grant_strings(&grants)
        } else {
            let detail = "Rechte oder Vorlage angeben.";
            return Err(invalid("permissions", "missing_selection", detail));
        };
        let grants = token_selection(tx, principal, &selected)
            .await?
            .ok_or_else(not_held)?;
        let until = expiry(new.valid_days)?;
        let (token, plaintext) = issue_token(tx, &owner, new.name, &grants, until, false).await?;
        let entry = Entry {
            source: "web",
            action: "token.issued",
            object_type: "api_token",
            object_id: Some(token.id.to_string()),
            summary: format!("Token '{}' ausgestellt", token.name),
            user_id: Some(principal.user_id),
            token_id: principal.token_id,
            detail: Some(format!(
                "Rechte: {}; Ablauf: {}",
                grants_text(&grants),
                token.expires_at.map_or("unbefristet".to_owned(), utc_iso)
            )),
        };
        record(tx, entry).await?;
        Ok(Issued {
            token,
            plaintext,
            grants,
        })
    }
    .await;
    settle(sqlite, result)
}

async fn replace_token_grants(
    tx: &mut Tx<'_>,
    token: &ApiToken,
    grants: &[Grant],
    actor_id: i64,
) -> Result<()> {
    let codes = permission_codes(tx).await?;
    // What stands now is what is replaced.
    let query = Query::<ApiTokenPermission>::new()
        .eq("api_token_id", token.id)
        .for_update();
    let old = tx.select(query).await?;
    let mut before: Vec<String> = old
        .iter()
        .filter_map(|row| {
            Some(label(&(
                codes.get(&row.permission_id)?.clone(),
                row.zone_id,
            )))
        })
        .collect();
    before.sort();
    for row in &old {
        tx.delete(row).await?;
    }
    insert_grants(tx, token.id, grants).await?;
    let mut after: Vec<String> = grants.iter().map(label).collect();
    after.sort();
    let list = |labels: Vec<String>| {
        if labels.is_empty() {
            "-".to_owned()
        } else {
            labels.join(", ")
        }
    };
    let entry = Entry {
        source: "web",
        action: "token.permissions_changed",
        object_type: "api_token",
        object_id: Some(token.id.to_string()),
        summary: format!("Rechte von Token '{}' geändert", token.name),
        user_id: Some(actor_id),
        detail: Some(format!("alt: {}; neu: {}", list(before), list(after))),
        ..Entry::default()
    };
    record(tx, entry).await?;
    Ok(())
}

async fn locked_token(tx: &mut Tx<'_>, token_id: i64) -> Result<Option<ApiToken>> {
    let query = Query::<ApiToken>::new().eq("id", token_id).for_update();
    Ok(tx.first(query).await?)
}

/// `PUT /access/tokens/{id}/permissions`
pub async fn change_token_permissions(
    signed_in: &mut SignedIn,
    token_id: i64,
    permissions: &[Grant],
) -> Result<()> {
    let sqlite = signed_in.sqlite();
    let (tx, principal) = (&mut signed_in.tx, &signed_in.principal);
    let result = async {
        for (code, _) in permissions {
            within(&[(code, MAX_CODE)])?;
        }
        need(principal, "token.self")?;
        own_token(tx, principal, token_id).await?;
        let grants = token_selection(tx, principal, &grant_strings(permissions))
            .await?
            .ok_or_else(not_held)?;
        let token = locked_token(tx, token_id)
            .await?
            .filter(|t| t.user_id == principal.user_id)
            .ok_or_else(own_token_missing)?;
        if token.revoked_at.is_some() || token.expires_at.is_some_and(|at| at <= utcnow()) {
            return Err(refuse(
                409,
                "token_not_active",
                "Widerrufene oder abgelaufene Token sind nicht bearbeitbar.",
            ));
        }
        replace_token_grants(tx, &token, &grants, principal.user_id).await
    }
    .await;
    settle(sqlite, result)
}

/// `POST /access/tokens/{id}/revoke`
pub async fn revoke_own_token(signed_in: &mut SignedIn, token_id: i64) -> Result<()> {
    let sqlite = signed_in.sqlite();
    let (tx, principal) = (&mut signed_in.tx, &signed_in.principal);
    let result = async {
        need(principal, "token.self")?;
        let token = own_token(tx, principal, token_id).await?;
        let token = locked_token(tx, token_id).await?.unwrap_or(token);
        admin::revoke_token(tx, &token, actor(principal)).await?;
        if token.source == "oauth" {
            // The refresh family too, or the token could be renewed.
            revoke_access_token(tx, &token).await?;
        }
        Ok(())
    }
    .await;
    settle(sqlite, result)
}

#[derive(Debug)]
pub struct KioskRequest<'a> {
    pub name: &'a str,
    pub zone_ids: &'a [i64],
    pub control_allowed: bool,
    pub valid_days: Option<i64>,
}

/// `POST /access/kiosk-tokens`
pub async fn issue_kiosk_access(signed_in: &mut SignedIn, new: KioskRequest<'_>) -> Result<Issued> {
    let sqlite = signed_in.sqlite();
    let (tx, principal) = (&mut signed_in.tx, &signed_in.principal);
    let result = async {
        within(&[(new.name, 128)])?;
        valid_days(new.valid_days)?;
        need(principal, "token.manage")?;
        let owner = owner(tx, principal).await?;
        if strip(new.name).is_empty() {
            let detail = "Das Token braucht einen Namen, sonst ist es an einem Tablet später \
                          nicht wiederzuerkennen.";
            return Err(invalid("name", "invalid_name", detail));
        }
        let names = zone_names(tx).await?;
        let mut zone_ids = Vec::new();
        for id in new.zone_ids {
            if !names.contains_key(id) {
                return Err(invalid("zone_ids", "unknown_zone", "Unbrauchbare Zone."));
            }
            if !zone_ids.contains(id) {
                zone_ids.push(*id);
            }
        }
        let until = expiry(new.valid_days)?;
        let (token, plaintext) = crate::kiosk::issue_kiosk_token(
            tx,
            &owner,
            new.name,
            &zone_ids,
            new.control_allowed,
            until,
        )
        .await
        .map_err(|error| match error {
            Error::Refused(text) => invalid("zone_ids", "kiosk_scope", &text),
            other => other,
        })?;
        let rooms: Vec<&str> = zone_ids
            .iter()
            .filter_map(|id| names.get(id).map(String::as_str))
            .collect();
        let entry = Entry {
            source: "web",
            action: "kiosk_token.issued",
            object_type: "api_token",
            object_id: Some(token.id.to_string()),
            summary: format!("Kiosk-Token '{}' ausgestellt", token.name),
            user_id: Some(principal.user_id),
            token_id: principal.token_id,
            detail: Some(format!(
                "Räume: {}; Bedienung: {}; Ablauf: {}",
                if rooms.is_empty() {
                    "-".to_owned()
                } else {
                    rooms.join(", ")
                },
                if new.control_allowed { "ja" } else { "nein" },
                token.expires_at.map_or("unbefristet".to_owned(), utc_iso)
            )),
        };
        record(tx, entry).await?;
        Ok(Issued {
            token,
            plaintext,
            grants: Vec::new(),
        })
    }
    .await;
    settle(sqlite, result)
}

/// `POST /access/kiosk-tokens/{id}/revoke`: anybody's, with `token.manage`.
pub async fn revoke_kiosk_access(signed_in: &mut SignedIn, token_id: i64) -> Result<()> {
    let sqlite = signed_in.sqlite();
    let (tx, principal) = (&mut signed_in.tx, &signed_in.principal);
    let result = async {
        need(principal, "token.manage")?;
        let token = tx.get::<ApiToken>(token_id).await?;
        let token = token
            .filter(|t| t.is_kiosk)
            .ok_or_else(|| refuse(404, "not_found", "Kiosk-Token nicht gefunden."))?;
        admin::revoke_token(tx, &token, actor(principal)).await
    }
    .await;
    settle(sqlite, result)
}

// --- the own account ---

/// `PUT /account/password`. The session alone is not enough: the current password is asked for,
/// throttled. Other sessions end, this one stays.
pub async fn change_own_password(
    signed_in: &mut SignedIn,
    throttle: &Throttle,
    current: &Password,
    new: &Password,
) -> Result<()> {
    let sqlite = signed_in.sqlite();
    let session_id = signed_in.session_id;
    let (tx, principal) = (&mut signed_in.tx, &signed_in.principal);
    let result = async {
        within(&[
            (current.expose(), MAX_PASSWORD),
            (new.expose(), MAX_PASSWORD),
        ])?;
        let user = owner(tx, principal).await?;
        // A key of its own: a wrong guess here does not delay the real sign-in.
        let key = format!("passwort:{}", user.id);
        let attempt = throttle.attempt(&key).await.map_err(|_| {
            refuse(
                429,
                "too_many_attempts",
                "Zu viele Versuche gleichzeitig. Bitte einen Moment warten und es erneut \
                 versuchen.",
            )
        })?;
        if !verify_password(current, &user.password_hash).await {
            return Err(Refusal::new(
                403,
                "wrong_password",
                "Das bisherige Passwort stimmt nicht.",
            )
            .field("current_password")
            .into());
        }
        attempt.succeeded();
        drop(attempt);
        admin::set_password(tx, &user, new, Some(session_id), actor(principal))
            .await
            .map_err(too_short("new_password"))
    }
    .await;
    settle(sqlite, result)
}

/// The sessions of the person that still work, the newest first.
pub async fn live_sessions(tx: &mut Tx<'_>, user_id: i64) -> Result<Vec<Session>> {
    let query = Query::<Session>::new()
        .eq("user_id", user_id)
        .is_null("revoked_at")
        .gt("expires_at", utcnow())
        .descending("created_at")
        .descending("id");
    Ok(tx.select(query).await?)
}

/// `POST /account/sessions/revoke-others`
pub async fn revoke_other_sessions(signed_in: &mut SignedIn) -> Result<usize> {
    let sqlite = signed_in.sqlite();
    let session_id = signed_in.session_id;
    let (tx, principal) = (&mut signed_in.tx, &signed_in.principal);
    let result = async {
        let ended = revoke_all_sessions(tx, principal.user_id, Some(session_id)).await?;
        session_entry(
            tx,
            principal,
            "session.revoked_others",
            format!("{ended} weitere Sitzung(en) beendet"),
        )
        .await?;
        Ok(ended)
    }
    .await;
    settle(sqlite, result)
}

async fn session_entry(
    tx: &mut Tx<'_>,
    principal: &Principal,
    action: &'static str,
    summary: String,
) -> Result<()> {
    let entry = Entry {
        source: "web",
        action,
        object_type: "user",
        object_id: Some(principal.user_id.to_string()),
        summary,
        user_id: Some(principal.user_id),
        ..Entry::default()
    };
    record(tx, entry).await?;
    Ok(())
}

/// `POST /account/sessions/{id}/revoke`: not the one doing the asking.
pub async fn revoke_one_session(signed_in: &mut SignedIn, id: i64) -> Result<()> {
    let sqlite = signed_in.sqlite();
    let session_id = signed_in.session_id;
    let (tx, principal) = (&mut signed_in.tx, &signed_in.principal);
    let result = async {
        let query = Query::<Session>::new().eq("id", id).for_update();
        // Somebody else's, ended and unknown sessions cannot be told apart.
        let entry = tx
            .first(query)
            .await?
            .filter(|s| {
                s.user_id == principal.user_id && s.revoked_at.is_none() && s.expires_at > utcnow()
            })
            .ok_or_else(|| refuse(404, "not_found", "Sitzung nicht gefunden."))?;
        if entry.id == session_id {
            return Err(refuse(
                409,
                "current_session",
                "Das ist die Sitzung, mit der Sie gerade arbeiten -- dafür gibt es Abmelden.",
            ));
        }
        let mut ended = entry.clone();
        ended.revoked_at = Some(utcnow());
        tx.update(&entry, &ended).await?;
        session_entry(
            tx,
            principal,
            "session.revoked",
            "Eine Sitzung beendet".to_owned(),
        )
        .await
    }
    .await;
    settle(sqlite, result)
}

/// `DELETE /account/passkeys/{id}`
pub async fn delete_own_passkey(signed_in: &mut SignedIn, passkey_id: i64) -> Result<()> {
    let sqlite = signed_in.sqlite();
    let (tx, principal) = (&mut signed_in.tx, &signed_in.principal);
    let result = async {
        let user = owner(tx, principal).await?;
        let query = Query::<UserPasskey>::new()
            .eq("id", passkey_id)
            .for_update();
        let passkey = tx
            .first(query)
            .await?
            .filter(|p| p.user_id == user.id)
            .ok_or_else(|| refuse(404, "not_found", "Passkey nicht gefunden."))?;
        remove_passkey(tx, &user, &passkey).await
    }
    .await;
    settle(sqlite, result)
}
