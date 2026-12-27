//! Changing users, groups and permissions (`domain/administration.py`): the rules, for every
//! adapter.
//!
//! - Nobody can lock everybody out: the last active holder of `user.manage` or `group.manage`
//!   can neither be deactivated nor lose the permission.
//! - A permission that is not zone-scoped carries no zone: it would never take effect.
//!
//! Every read that such a decision rests on is a locking read.

use std::collections::{BTreeMap, BTreeSet};

use thermoctl_db::models::{
    AccessGroup, ApiToken, GroupPermission, Permission, User, UserAccessGroup,
};
use thermoctl_db::{Cond, Query, Tx, Value, utcnow};

use crate::audit::{Entry, record};
use crate::authz::{group_ids, permission_codes};
use crate::error::{Error, Result};
use crate::oauth::revoke_account_access;
use crate::passkeys::remove_all_passkeys;
use crate::passwords::hash_password;
use crate::principal::{Grant, UiProfile};
use crate::secret::Password;
use crate::sessions::revoke_all_sessions;
use crate::text::strip;

pub const ADMIN_PERMISSION: &str = "user.manage";
pub const GROUP_PERMISSION: &str = "group.manage";
/// Permissions whose last holder must not disappear.
pub const GUARDED_PERMISSIONS: [&str; 2] = [ADMIN_PERMISSION, GROUP_PERMISSION];

pub const COLLISION: &str = "Gleichzeitig hat jemand anderes etwas an der Verwaltung geändert. \
     Es wurde nichts geändert -- bitte die Seite neu laden und es erneut versuchen.";

fn refused(text: impl Into<String>) -> Error {
    Error::Refused(text.into())
}

fn actor_entry<'a>(
    source: &'a str,
    action: &'a str,
    object_type: &'a str,
    object_id: i64,
    summary: String,
    actor_id: Option<i64>,
) -> Entry<'a> {
    Entry {
        source,
        action,
        object_type,
        object_id: Some(object_id.to_string()),
        summary,
        user_id: actor_id,
        ..Entry::default()
    }
}

/// Who changes what, for the audit log.
#[derive(Debug, Clone, Copy)]
pub struct Actor<'a> {
    pub user_id: Option<i64>,
    /// `web`, `api`, `mcp`, …
    pub source: &'a str,
}

/// First thing in every change that can take away the last holder of a guarded permission, and
/// before it writes anything: the two permission rows are what such changes queue up on.
pub async fn lock_guarded_permissions(tx: &mut Tx<'_>) -> Result<()> {
    let codes = GUARDED_PERMISSIONS.map(Value::from).to_vec();
    let query = Query::<Permission>::new()
        .filter(Cond::In("code", codes))
        .ascending("code")
        .for_update();
    tx.select(query).await?;
    Ok(())
}

async fn permission_id(tx: &mut Tx<'_>, code: &str) -> Result<Option<i64>> {
    let query = Query::<Permission>::new().eq("code", code);
    Ok(tx.first(query).await?.map(|permission| permission.id))
}

/// The entries that grant `code` plant-wide.
async fn plant_wide(tx: &mut Tx<'_>, code: &str) -> Result<Vec<GroupPermission>> {
    let Some(permission) = permission_id(tx, code).await? else {
        return Ok(Vec::new());
    };
    let query = Query::<GroupPermission>::new()
        .eq("permission_id", permission)
        .is_null("zone_id")
        .for_update();
    Ok(tx.select(query).await?)
}

async fn members(tx: &mut Tx<'_>, groups: &[i64]) -> Result<Vec<User>> {
    if groups.is_empty() {
        return Ok(Vec::new());
    }
    let groups = groups.iter().map(|id| Value::from(*id)).collect();
    let query = Query::<UserAccessGroup>::new()
        .filter(Cond::In("access_group_id", groups))
        .for_update();
    let ids: BTreeSet<i64> = tx.select(query).await?.iter().map(|m| m.user_id).collect();
    if ids.is_empty() {
        return Ok(Vec::new());
    }
    let ids = ids.into_iter().map(Value::from).collect();
    let query = Query::<User>::new()
        .filter(Cond::In("id", ids))
        .for_update();
    Ok(tx.select(query).await?)
}

/// Everybody who holds `code` plant-wide: all accounts, or only the active ones.
async fn users_with(tx: &mut Tx<'_>, code: &str, only_active: bool) -> Result<BTreeSet<i64>> {
    let groups: Vec<i64> = plant_wide(tx, code)
        .await?
        .iter()
        .map(|entry| entry.access_group_id)
        .collect();
    let users = members(tx, &groups).await?.into_iter();
    Ok(users
        .filter(|user| user.is_active || !only_active)
        .map(|user| user.id)
        .collect())
}

/// Inactive accounts included: otherwise deactivating a second account for a moment would make
/// its "only holder".
pub async fn holders_of(tx: &mut Tx<'_>, code: &str) -> Result<BTreeSet<i64>> {
    users_with(tx, code, false).await
}

pub async fn is_sole_holder(tx: &mut Tx<'_>, user_id: i64, code: &str) -> Result<bool> {
    Ok(holders_of(tx, code).await? == BTreeSet::from([user_id]))
}

/// The guarded permissions of which this user is the last active holder.
async fn last_holder_of(tx: &mut Tx<'_>, user: &User) -> Result<Vec<&'static str>> {
    let mut held = Vec::new();
    for code in GUARDED_PERMISSIONS {
        if users_with(tx, code, true).await? == BTreeSet::from([user.id]) {
            held.push(code);
        }
    }
    Ok(held)
}

fn manages(code: &str) -> &'static str {
    if code == ADMIN_PERMISSION {
        "Benutzer verwalten"
    } else {
        "Gruppen und Rechte verwalten"
    }
}

/// What a new account is made of.
#[derive(Debug)]
pub struct NewUser<'a> {
    pub username: &'a str,
    pub display_name: &'a str,
    pub password: &'a Password,
    pub group_ids: &'a [i64],
}

pub async fn create_user(tx: &mut Tx<'_>, new: NewUser<'_>, actor: Actor<'_>) -> Result<User> {
    let username = new.username;
    if strip(username).is_empty() {
        return Err(refused("Der Benutzername darf nicht leer sein."));
    }
    let present = Query::<User>::new().eq("username", username);
    if tx.first(present).await?.is_some() {
        return Err(refused(format!(
            "Den Benutzernamen '{username}' gibt es bereits."
        )));
    }
    let hash = hash_password(new.password).await?;
    let mut user = User::new(username.to_owned(), new.display_name.to_owned(), hash);
    user.id = tx.insert(&user).await?;
    for group_id in new.group_ids {
        tx.insert(&UserAccessGroup::new(user.id, *group_id)).await?;
    }
    let summary = format!("Benutzer '{username}' angelegt");
    let entry = actor_entry(
        actor.source,
        "user.created",
        "user",
        user.id,
        summary,
        actor.user_id,
    );
    record(tx, entry).await?;
    Ok(user)
}

/// Deactivating also ends the account's access for good: tokens, OAuth grants, sessions and
/// passkeys. Reactivating does not bring them back, and clears the sessions and passkeys an
/// account locked by an older version still has. Accounts are never deleted.
pub async fn set_user_active(
    tx: &mut Tx<'_>,
    user: &User,
    active: bool,
    actor: Actor<'_>,
) -> Result<()> {
    if !active {
        lock_guarded_permissions(tx).await?;
        if let Some(code) = last_holder_of(tx, user).await?.first() {
            return Err(refused(format!(
                "'{}' ist der letzte aktive Benutzer mit dem Recht {code}. Wird er \
                 deaktiviert, kann niemand mehr {} — der Zugang wäre nur noch über die \
                 Datenbank zu retten.",
                user.username,
                manages(code)
            )));
        }
    }
    let mut changed = user.clone();
    changed.is_active = active;
    tx.update(user, &changed).await?;
    let mut ended = Vec::new();
    if !active {
        ended.push((
            "Token widerrufen",
            revoke_account_access(tx, user.id).await?,
        ));
    }
    if !(active && user.is_active) {
        ended.push((
            "Sitzungen beendet",
            revoke_all_sessions(tx, user.id, None).await?,
        ));
        ended.push(("Passkeys entfernt", remove_all_passkeys(tx, user.id).await?));
    }
    let (action, word) = if active {
        ("user.activated", "aktiviert")
    } else {
        ("user.deactivated", "deaktiviert")
    };
    // Reactivating names it only if there was something left to end.
    let detail = (!active || ended.iter().any(|(_, count)| *count > 0)).then(|| {
        let parts: Vec<String> = ended
            .iter()
            .map(|(what, count)| format!("{what}: {count}"))
            .collect();
        parts.join(", ")
    });
    let summary = format!("Benutzer '{}' {word}", user.username);
    let mut entry = actor_entry(
        actor.source,
        action,
        "user",
        user.id,
        summary,
        actor.user_id,
    );
    entry.detail = detail;
    record(tx, entry).await?;
    Ok(())
}

async fn grants_plant_wide(tx: &mut Tx<'_>, group_id: Option<i64>, code: &str) -> Result<bool> {
    let Some(group_id) = group_id else {
        return Ok(false);
    };
    let entries = plant_wide(tx, code).await?;
    Ok(entries
        .iter()
        .any(|entry| entry.access_group_id == group_id))
}

/// Puts a user into exactly one group, or into none.
pub async fn set_user_group(
    tx: &mut Tx<'_>,
    user: &User,
    group_id: Option<i64>,
    actor: Actor<'_>,
) -> Result<()> {
    lock_guarded_permissions(tx).await?;
    let new_group = match group_id {
        None => None,
        Some(id) => Some(
            tx.get::<AccessGroup>(id)
                .await?
                .ok_or_else(|| refused("Die Gruppe gibt es nicht."))?,
        ),
    };
    let query = Query::<UserAccessGroup>::new()
        .eq("user_id", user.id)
        .for_update();
    let current = tx.select(query).await?;
    let old: BTreeSet<i64> = current.iter().map(|m| m.access_group_id).collect();
    if old == group_id.into_iter().collect() {
        return Ok(());
    }
    if user.is_active {
        for code in last_holder_of(tx, user).await? {
            if !grants_plant_wide(tx, group_id, code).await? {
                return Err(refused(format!(
                    "'{}' ist der letzte aktive Benutzer mit dem Recht {code}. Diese Gruppe \
                     würde ihm das Recht nehmen, und niemand könnte mehr {}.",
                    user.username,
                    manages(code)
                )));
            }
        }
    }
    let mut old_names = Vec::new();
    for id in group_ids(tx, user.id).await? {
        if let Some(group) = tx.get::<AccessGroup>(id).await? {
            old_names.push(group.name);
        }
    }
    old_names.sort();
    let without = "ohne Gruppe".to_owned();
    let old_label = if old_names.is_empty() {
        without.clone()
    } else {
        old_names.join(", ")
    };
    let new_label = new_group.map_or(without, |group| group.name);
    for membership in &current {
        tx.delete(membership).await?;
    }
    if let Some(group_id) = group_id {
        tx.insert(&UserAccessGroup::new(user.id, group_id)).await?;
    }
    let summary = format!(
        "Gruppe von '{}' geändert: {old_label} -> {new_label}",
        user.username
    );
    let entry = actor_entry(
        actor.source,
        "user.group_changed",
        "user",
        user.id,
        summary,
        actor.user_id,
    );
    record(tx, entry).await?;
    Ok(())
}

/// Sets a new password and ends this user's sessions, all but `keep_session_id`.
pub async fn set_password(
    tx: &mut Tx<'_>,
    user: &User,
    new_password: &Password,
    keep_session_id: Option<i64>,
    actor: Actor<'_>,
) -> Result<()> {
    let mut changed = user.clone();
    changed.password_hash = hash_password(new_password).await?;
    tx.update(user, &changed).await?;
    let ended = revoke_all_sessions(tx, user.id, keep_session_id).await?;
    let summary = format!(
        "Passwort von '{}' geändert, {ended} weitere Sitzung(en) beendet",
        user.username
    );
    let entry = actor_entry(
        actor.source,
        "user.password_changed",
        "user",
        user.id,
        summary,
        actor.user_id,
    );
    record(tx, entry).await?;
    Ok(())
}

pub async fn create_group(
    tx: &mut Tx<'_>,
    name: &str,
    description: Option<&str>,
    profile: UiProfile,
    actor: Actor<'_>,
) -> Result<AccessGroup> {
    if strip(name).is_empty() {
        return Err(refused("Der Gruppenname darf nicht leer sein."));
    }
    let present = Query::<AccessGroup>::new().eq("name", name);
    if tx.first(present).await?.is_some() {
        return Err(refused(format!("Die Gruppe '{name}' gibt es bereits.")));
    }
    let mut group = AccessGroup::new(name.to_owned());
    group.description = description.map(str::to_owned);
    group.ui_profile = profile.code().to_owned();
    group.id = tx.insert(&group).await?;
    let summary = format!("Gruppe '{name}' angelegt ({})", profile.code());
    let entry = actor_entry(
        actor.source,
        "group.created",
        "access_group",
        group.id,
        summary,
        actor.user_id,
    );
    record(tx, entry).await?;
    Ok(group)
}

/// Changes how the group's members see the interface; never what they may do.
pub async fn set_group_ui_profile(
    tx: &mut Tx<'_>,
    group: &AccessGroup,
    profile: UiProfile,
    actor: Actor<'_>,
) -> Result<()> {
    if UiProfile::parse(Some(&group.ui_profile)) == profile {
        return Ok(());
    }
    let mut changed = group.clone();
    changed.ui_profile = profile.code().to_owned();
    tx.update(group, &changed).await?;
    let summary = format!(
        "Oberfläche von '{}' auf {} gestellt",
        group.name,
        profile.code()
    );
    let entry = actor_entry(
        actor.source,
        "group.ui_profile_changed",
        "access_group",
        group.id,
        summary,
        actor.user_id,
    );
    record(tx, entry).await?;
    Ok(())
}

/// Refuses if `group` is the only source of a guarded permission for an active user.
async fn keeps_an_administrator(
    tx: &mut Tx<'_>,
    group: &AccessGroup,
    codes: &[&str],
) -> Result<()> {
    for code in codes {
        if users_with(tx, code, true).await?.is_empty() {
            continue;
        }
        let elsewhere: Vec<i64> = plant_wide(tx, code)
            .await?
            .iter()
            .map(|entry| entry.access_group_id)
            .filter(|id| *id != group.id)
            .collect();
        if !members(tx, &elsewhere).await?.iter().any(|u| u.is_active) {
            return Err(refused(format!(
                "Über '{}' läuft das einzige verbliebene {code}. Ohne sie kann niemand mehr {}.",
                group.name,
                manages(code)
            )));
        }
    }
    Ok(())
}

pub async fn delete_group(tx: &mut Tx<'_>, group: &AccessGroup, actor: Actor<'_>) -> Result<()> {
    if group.is_builtin {
        return Err(refused(format!(
            "'{}' ist eine eingebaute Gruppe und kann nicht gelöscht werden. Ihre Rechte \
             lassen sich aber ändern.",
            group.name
        )));
    }
    lock_guarded_permissions(tx).await?;
    keeps_an_administrator(tx, group, &GUARDED_PERMISSIONS).await?;
    tx.delete(group).await?;
    let summary = format!("Gruppe '{}' gelöscht", group.name);
    let entry = actor_entry(
        actor.source,
        "group.deleted",
        "access_group",
        group.id,
        summary,
        actor.user_id,
    );
    record(tx, entry).await?;
    Ok(())
}

/// Grants `code` to a group, plant-wide or for one zone.
pub async fn grant_permission(
    tx: &mut Tx<'_>,
    group: &AccessGroup,
    code: &str,
    zone_id: Option<i64>,
    actor: Actor<'_>,
) -> Result<GroupPermission> {
    let query = Query::<Permission>::new().eq("code", code);
    let Some(permission) = tx.first(query).await? else {
        return Err(refused(format!("Das Recht '{code}' gibt es nicht.")));
    };
    if !permission.is_zone_scoped && zone_id.is_some() {
        return Err(refused(format!(
            "Das Recht '{code}' gilt für die ganze Anlage und lässt sich nicht auf eine \
             einzelne Zone einschränken."
        )));
    }
    let present = Query::<GroupPermission>::new()
        .eq("access_group_id", group.id)
        .eq("permission_id", permission.id);
    let present = match zone_id {
        None => present.is_null("zone_id"),
        Some(zone_id) => present.eq("zone_id", zone_id),
    };
    if let Some(entry) = tx.first(present).await? {
        return Ok(entry);
    }
    let mut entry = GroupPermission::new(group.id, permission.id);
    entry.zone_id = zone_id;
    entry.id = tx.insert(&entry).await?;
    let summary = format!("Recht {code} an '{}' vergeben", group.name);
    let mut line = actor_entry(
        actor.source,
        "group.permission_granted",
        "access_group",
        group.id,
        summary,
        actor.user_id,
    );
    line.detail = zone_id.map(|zone_id| format!("eingeschränkt auf Zone {zone_id}"));
    record(tx, line).await?;
    Ok(entry)
}

pub async fn revoke_permission(
    tx: &mut Tx<'_>,
    entry: &GroupPermission,
    actor: Actor<'_>,
) -> Result<()> {
    let group = tx.get::<AccessGroup>(entry.access_group_id).await?;
    let permission = tx.get::<Permission>(entry.permission_id).await?;
    let (Some(group), Some(permission)) = (group, permission) else {
        return Err(Error::Internal("entry without group or permission"));
    };
    let code = permission.code.as_str();
    if GUARDED_PERMISSIONS.contains(&code) && entry.zone_id.is_none() {
        lock_guarded_permissions(tx).await?;
        keeps_an_administrator(tx, &group, &[code]).await?;
    }
    tx.delete(entry).await?;
    let summary = format!("Recht {code} von '{}' entzogen", group.name);
    let line = actor_entry(
        actor.source,
        "group.permission_revoked",
        "access_group",
        group.id,
        summary,
        actor.user_id,
    );
    record(tx, line).await?;
    Ok(())
}

/// Brings a group to exactly the wanted permissions. Returns how many were granted and revoked.
pub async fn set_group_permissions(
    tx: &mut Tx<'_>,
    group: &AccessGroup,
    wanted: &BTreeSet<Grant>,
    actor: Actor<'_>,
) -> Result<(usize, usize)> {
    lock_guarded_permissions(tx).await?;
    let codes = permission_codes(tx).await?;
    let query = Query::<GroupPermission>::new()
        .eq("access_group_id", group.id)
        .for_update();
    let mut present = BTreeMap::new();
    for entry in tx.select(query).await? {
        let code = codes
            .get(&entry.permission_id)
            .ok_or(Error::Internal("entry of an unknown permission"))?;
        present.insert((code.clone(), entry.zone_id), entry);
    }
    let order = |grant: &&Grant| (grant.0.clone(), grant.1.unwrap_or(0));
    let mut added: Vec<&Grant> = wanted.iter().filter(|g| !present.contains_key(g)).collect();
    added.sort_by_key(order);
    for (code, zone_id) in &added {
        grant_permission(tx, group, code, *zone_id, actor).await?;
    }
    // Granted first: moving an administrator permission to another scope must not stop halfway.
    let mut revoked = 0;
    for (grant, entry) in &present {
        if !wanted.contains(grant) {
            revoke_permission(tx, entry, actor).await?;
            revoked += 1;
        }
    }
    Ok((added.len(), revoked))
}

/// The row stays as history. A token that is revoked already stays as it is.
pub async fn revoke_token(tx: &mut Tx<'_>, token: &ApiToken, actor: Actor<'_>) -> Result<()> {
    if token.revoked_at.is_some() {
        return Ok(());
    }
    let mut revoked = token.clone();
    revoked.revoked_at = Some(utcnow());
    tx.update(token, &revoked).await?;
    let summary = format!("Token '{}' widerrufen", token.name);
    let entry = actor_entry(
        actor.source,
        "token.revoked",
        "api_token",
        token.id,
        summary,
        actor.user_id,
    );
    record(tx, entry).await?;
    Ok(())
}
