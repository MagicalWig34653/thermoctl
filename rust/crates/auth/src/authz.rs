//! The one implementation of "may they?". Everything not granted is denied.

use std::collections::{BTreeMap, BTreeSet};

use thermoctl_db::models::{
    AccessGroup, ApiToken, ApiTokenPermission, GroupPermission, Permission, User, UserAccessGroup,
    Zone,
};
use thermoctl_db::{Query, Tx, utcnow};

use crate::error::{Error, Result};
use crate::principal::{Grant, Principal, UiProfile};
use crate::tokens::TokenKind;

/// A plant-wide permission covers every zone, a zone's only that zone, and never the plant.
pub fn has_permission(principal: &Principal, code: &str, zone_id: Option<i64>) -> bool {
    holds(&principal.grants, code, zone_id)
}

pub(crate) fn holds(grants: &BTreeSet<Grant>, code: &str, zone_id: Option<i64>) -> bool {
    grants
        .iter()
        .any(|(held, zone)| held == code && (zone.is_none() || *zone == zone_id))
}

pub fn require(principal: &Principal, code: &str, zone_id: Option<i64>) -> Result<()> {
    if has_permission(principal, code, zone_id) {
        return Ok(());
    }
    let zone = zone_id.map_or(String::new(), |id| format!(" für Zone {id}"));
    Err(Error::Forbidden(format!("Recht {code} fehlt{zone}")))
}

/// How far a permission reaches. A scope without any zone does not exist: that is no scope.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum Scope {
    Plant,
    Zones(BTreeSet<i64>),
}

impl Scope {
    /// Entries without a zone are covered plant-wide only.
    pub fn covers(&self, zone_id: Option<i64>) -> bool {
        match (self, zone_id) {
            (Self::Plant, _) => true,
            (Self::Zones(zones), Some(id)) => zones.contains(&id),
            (Self::Zones(_), None) => false,
        }
    }
}

pub fn permission_scope(principal: &Principal, code: &str) -> Option<Scope> {
    if has_permission(principal, code, None) {
        return Some(Scope::Plant);
    }
    let zones: BTreeSet<i64> = principal
        .grants
        .iter()
        .filter(|(held, _)| held == code)
        .filter_map(|(_, zone)| *zone)
        .collect();
    (!zones.is_empty()).then_some(Scope::Zones(zones))
}

pub fn require_scope(principal: &Principal, code: &str) -> Result<Scope> {
    permission_scope(principal, code).ok_or_else(|| Error::Forbidden(format!("Recht {code} fehlt")))
}

/// In display order. Every list of zones goes through here.
pub async fn visible_zones(
    tx: &mut Tx<'_>,
    principal: &Principal,
    code: &str,
) -> Result<Vec<Zone>> {
    let query = Query::<Zone>::new()
        .ascending("sort_order")
        .ascending("name");
    let query = match permission_scope(principal, code) {
        None => return Ok(Vec::new()),
        Some(Scope::Plant) => query,
        Some(Scope::Zones(zones)) => query.one_of("id", zones),
    };
    Ok(tx.select(query).await?)
}

/// Unknown and not visible are both `None`, so that an answer never tells whether a zone exists.
pub async fn visible_zone(
    tx: &mut Tx<'_>,
    principal: &Principal,
    zone_id: i64,
    code: &str,
) -> Result<Option<Zone>> {
    let zones = visible_zones(tx, principal, code).await?;
    Ok(zones.into_iter().find(|zone| zone.id == zone_id))
}

pub(crate) async fn permission_codes(tx: &mut Tx<'_>) -> Result<BTreeMap<i64, String>> {
    let permissions = tx.select(Query::<Permission>::new()).await?;
    Ok(permissions.into_iter().map(|p| (p.id, p.code)).collect())
}

pub(crate) async fn permission_ids(tx: &mut Tx<'_>) -> Result<BTreeMap<String, i64>> {
    let permissions = tx.select(Query::<Permission>::new()).await?;
    Ok(permissions.into_iter().map(|p| (p.code, p.id)).collect())
}

pub(crate) async fn group_ids(tx: &mut Tx<'_>, user_id: i64) -> Result<Vec<i64>> {
    let memberships = Query::<UserAccessGroup>::new().eq("user_id", user_id);
    let rows = tx.select(memberships).await?;
    Ok(rows.into_iter().map(|row| row.access_group_id).collect())
}

/// What the user's groups grant, whether or not the account is active.
pub(crate) async fn assigned_grants(tx: &mut Tx<'_>, user_id: i64) -> Result<BTreeSet<Grant>> {
    let groups = group_ids(tx, user_id).await?;
    if groups.is_empty() {
        return Ok(BTreeSet::new());
    }
    let codes = permission_codes(tx).await?;
    let rows = tx
        .select(Query::<GroupPermission>::new().one_of("access_group_id", groups))
        .await?;
    Ok(named(
        &codes,
        rows.iter().map(|row| (row.permission_id, row.zone_id)),
    ))
}

fn named(
    codes: &BTreeMap<i64, String>,
    rows: impl Iterator<Item = (i64, Option<i64>)>,
) -> BTreeSet<Grant> {
    rows.filter_map(|(id, zone)| codes.get(&id).map(|code| (code.clone(), zone)))
        .collect()
}

/// The rows of a token as they were granted, without regard to its owner.
pub(crate) async fn token_grants(tx: &mut Tx<'_>, token_id: i64) -> Result<BTreeSet<Grant>> {
    let codes = permission_codes(tx).await?;
    let rows = tx
        .select(Query::<ApiTokenPermission>::new().eq("api_token_id", token_id))
        .await?;
    Ok(named(
        &codes,
        rows.iter().map(|row| (row.permission_id, row.zone_id)),
    ))
}

/// An inactive user has no permission at all.
pub async fn principal_for_user(tx: &mut Tx<'_>, user: &User) -> Result<Principal> {
    let mut principal = Principal::new(user.id, []);
    if user.is_active {
        principal.grants = assigned_grants(tx, user.id).await?;
        let groups = group_ids(tx, user.id).await?;
        if !groups.is_empty() {
            let rows = tx
                .select(Query::<AccessGroup>::new().one_of("id", groups))
                .await?;
            principal.ui_profile = UiProfile::combined(
                rows.iter()
                    .map(|group| UiProfile::parse(Some(&group.ui_profile))),
            );
        }
    }
    Ok(principal)
}

/// The token's grants as far as its owner still holds them, decided anew on every request.
pub async fn principal_for_token(tx: &mut Tx<'_>, token: &ApiToken) -> Result<Principal> {
    let mut principal = Principal::new(token.user_id, []);
    principal.token_id = Some(token.id);
    let expired = token.expires_at.is_some_and(|at| at <= utcnow());
    if token.revoked_at.is_some() || expired || TokenKind::of(token).is_none() {
        return Ok(principal);
    }
    let Some(owner) = tx.get::<User>(token.user_id).await? else {
        return Ok(principal);
    };
    let owner = principal_for_user(tx, &owner).await?;
    principal.ui_profile = owner.ui_profile;
    principal.grants = token_grants(tx, token.id)
        .await?
        .into_iter()
        .filter(|(code, zone)| has_permission(&owner, code, *zone))
        .collect();
    Ok(principal)
}

pub struct PermissionArea {
    pub title: &'static str,
    pub detail: &'static str,
    pub codes: &'static [&'static str],
}

/// Every permission exactly once, by area, as a person looks for it.
pub const PERMISSION_AREAS: [PermissionArea; 5] = [
    PermissionArea {
        title: "Sehen und bedienen",
        detail: "Was im Alltag gebraucht wird.",
        codes: &[
            "zone.read",
            "setpoint.write",
            "override.create",
            "override.cancel",
            "report.create",
            "meter.read",
        ],
    },
    PermissionArea {
        title: "Zonen und Zeitpläne",
        detail: "Die Anlage umbauen statt sie zu bedienen.",
        codes: &["zone.manage", "schedule.manage", "mode.manage"],
    },
    PermissionArea {
        title: "Geräte",
        detail: "Sensoren, Ventile und ihre Zuordnung zu Zonen, dazu die Wasserzähler.",
        codes: &["device.read", "device.manage", "meter.manage"],
    },
    PermissionArea {
        title: "Betrieb der Anlage",
        detail: "Globale Vorgaben und die gespeicherte Freigabe. Erst nach einem Neustart gehen \
                 Sollwerte an selbstregelnde Thermostatventile und Ein/Aus-Befehle an \
                 gewöhnliche Aktoren. Das Recht für die Fernüberwachung liest nur den \
                 Betriebszustand und ändert nichts. Die Stellprobe schaltet einen Ausgang \
                 höchstens 5 Minuten ein, nur bei eingeschalteter Regelung.",
        codes: &[
            "setting.manage",
            "control.arm",
            "control.disarm",
            "vacation.manage",
            "health.read",
            "control.probe",
        ],
    },
    PermissionArea {
        title: "Benutzer und Zugang",
        detail: "Wer sich anmelden darf und wer was sehen kann.",
        codes: &[
            "user.manage",
            "group.manage",
            "token.self",
            "token.manage",
            "audit.read",
        ],
    },
];
