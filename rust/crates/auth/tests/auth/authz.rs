//! "May they?" for every kind of principal, permission and zone, compared with Python.

use std::collections::BTreeSet;

use crate::common::{
    Python, World, api_token, grants, note, python_interpreter, seconds_from_now, worlds,
};
use serde_json::{Value as Json, json};
use thermoctl_auth::authz::{
    PERMISSION_AREAS, Scope, has_permission, permission_scope, principal_for_token,
    principal_for_user, require, require_scope, visible_zone, visible_zones,
};
use thermoctl_auth::{Error, Principal, UiProfile};
use thermoctl_db::models::{
    AccessGroup, ApiToken, GroupPermission, Permission, User, UserAccessGroup,
};
use thermoctl_db::utcnow;

fn principal(held: &[(&str, Option<i64>)]) -> Principal {
    Principal::new(
        1,
        held.iter().map(|(code, zone)| ((*code).to_owned(), *zone)),
    )
}

#[test]
fn a_plant_wide_permission_covers_every_zone() {
    let p = principal(&[("zone.read", None)]);
    assert!(has_permission(&p, "zone.read", Some(1)));
    assert!(has_permission(&p, "zone.read", Some(2)));
    assert!(has_permission(&p, "zone.read", None));
}

#[test]
fn a_zone_permission_covers_no_other_zone_and_not_the_plant() {
    let p = principal(&[("zone.read", Some(1))]);
    assert!(has_permission(&p, "zone.read", Some(1)));
    assert!(!has_permission(&p, "zone.read", Some(2)));
    assert!(!has_permission(&p, "zone.read", None));
}

#[test]
fn unknown_and_other_permissions_are_denied() {
    let p = principal(&[("zone.read", None), ("setpoint.write", Some(1))]);
    for code in [
        "",
        "zone",
        "zone.read ",
        "ZONE.READ",
        "zone.readx",
        "setpoint.write",
        "nonsense",
    ] {
        assert!(!has_permission(&p, code, None), "{code:?}");
        assert!(!has_permission(&p, code, Some(2)), "{code:?}");
    }
}

#[test]
fn a_refusal_names_permission_and_zone_even_zone_zero() {
    let p = principal(&[]);
    let text = |zone| require(&p, "zone.read", zone).unwrap_err().to_string();
    assert_eq!(text(None), "Recht zone.read fehlt");
    assert_eq!(text(Some(0)), "Recht zone.read fehlt für Zone 0");
    assert_eq!(
        require_scope(&p, "zone.read"),
        Err(Error::Forbidden("Recht zone.read fehlt".to_owned()))
    );
}

#[test]
fn a_scope_is_the_plant_or_some_zones() {
    let p = principal(&[
        ("a", None),
        ("a", Some(1)),
        ("b", Some(1)),
        ("b", Some(2)),
        ("c", Some(3)),
    ]);
    let a = permission_scope(&p, "a").expect("scope");
    assert_eq!(a, Scope::Plant);
    assert!(a.covers(None) && a.covers(Some(9)));
    let b = permission_scope(&p, "b").expect("scope");
    assert_eq!(b, Scope::Zones(BTreeSet::from([1, 2])));
    assert!(b.covers(Some(2)) && !b.covers(Some(3)) && !b.covers(None));
    assert_eq!(permission_scope(&p, "d"), None);
}

/// A world with every kind of principal: users and tokens in all states, over two zones.
async fn populate(world: &World) {
    let bad = world.zone("bad").await;
    let kueche = world.zone("kueche").await;
    world.zone("flur").await;
    let codes: Vec<String> = world
        .all::<Permission>()
        .await
        .into_iter()
        .map(|p| p.code)
        .collect();
    let everything: Vec<(&str, Option<i64>)> = codes.iter().map(|c| (c.as_str(), None)).collect();
    let in_bad: Vec<(&str, Option<i64>)> = codes.iter().map(|c| (c.as_str(), Some(bad))).collect();

    let admin = world.user("admin", &everything).await;
    let tenant = world.user("tenant", &in_bad).await;
    let mixed = world
        .user(
            "mixed",
            &[("zone.read", None), ("setpoint.write", Some(kueche))],
        )
        .await;
    let nobody = world
        .insert(&User::new("n".into(), "n".into(), "-".into()))
        .await;
    let inactive = world.user("inactive", &everything).await;
    world
        .change::<User>(inactive, |u| u.is_active = false)
        .await;

    let second = world
        .group(
            "second",
            &[("zone.read", Some(bad)), ("device.read", Some(kueche))],
        )
        .await;
    for user in [tenant, mixed, nobody] {
        world.join(user, second).await;
    }
    let tenants = world
        .group("tenants", &[("report.create", Some(bad))])
        .await;
    world
        .change::<AccessGroup>(tenants, |g| g.ui_profile = "tenant".into())
        .await;
    let only_tenant = world
        .insert(&User::new("t".into(), "t".into(), "-".into()))
        .await;
    world.join(only_tenant, tenants).await;
    world.join(tenant, tenants).await;
    let odd = world.group("odd", &[("zone.manage", Some(kueche))]).await;
    world
        .change::<AccessGroup>(odd, |g| g.ui_profile = "something new".into())
        .await;
    let odd_user = world
        .insert(&User::new("o".into(), "o".into(), "-".into()))
        .await;
    world.join(odd_user, odd).await;

    let mut number = 0;
    for owner in [admin, tenant, mixed, nobody, inactive, only_tenant] {
        for state in [
            "live", "expiring", "expired", "revoked", "kiosk", "oauth", "bare",
        ] {
            number += 1;
            let mut token = api_token(owner, &format!("{number:064}"));
            match state {
                "expiring" => token.expires_at = Some(seconds_from_now(3600)),
                "expired" => token.expires_at = Some(seconds_from_now(-1)),
                "revoked" => token.revoked_at = Some(utcnow()),
                "kiosk" => token.is_kiosk = true,
                "oauth" => token.source = "oauth".into(),
                _ => {}
            }
            let id = world.insert(&token).await;
            if state == "bare" {
                continue;
            }
            for (code, zone) in [
                ("zone.read", None),
                ("zone.read", Some(bad)),
                ("setpoint.write", Some(bad)),
                ("setpoint.write", Some(kueche)),
                ("device.read", None),
                ("user.manage", None),
                ("report.create", Some(bad)),
            ] {
                world.grant_token(id, code, zone).await;
            }
        }
    }
}

fn scope(scope: Option<Scope>) -> Json {
    match scope {
        None => Json::Null,
        Some(Scope::Plant) => json!("plant"),
        Some(Scope::Zones(zones)) => json!(zones),
    }
}

async fn checks(world: &World, p: &Principal, codes: &[String], zones: &[Option<i64>]) -> Json {
    let mut tx = world.tx().await;
    let mut result = serde_json::Map::new();
    for code in codes {
        let refusal = |answer: Result<(), Error>| match answer {
            Ok(()) => Json::Null,
            Err(error) => json!(error.to_string()),
        };
        let mut one = Vec::new();
        for id in zones.iter().flatten() {
            let zone = visible_zone(&mut tx, p, *id, code).await.expect("zone");
            one.push(zone.is_some());
        }
        let visible = visible_zones(&mut tx, p, code).await.expect("zones");
        let held = permission_scope(p, code);
        let entry = json!({
            "zones": zones.iter().map(|z| refusal(require(p, code, *z))).collect::<Vec<_>>(),
            "has": zones.iter().map(|z| has_permission(p, code, *z)).collect::<Vec<_>>(),
            "visible": visible.iter().map(|z| z.id).collect::<Vec<_>>(),
            "one": one,
            "covers": zones.iter()
                .map(|z| held.as_ref().is_some_and(|s| s.covers(*z)))
                .collect::<Vec<_>>(),
            "require_scope": match require_scope(p, code) {
                Ok(held) => scope(Some(held)),
                Err(error) => json!(error.to_string()),
            },
            "scope": scope(held),
        });
        result.insert(code.clone(), entry);
    }
    Json::Object(result)
}

fn described(p: &Principal) -> Json {
    json!({"user_id": p.user_id, "token_id": p.token_id, "grants": grants(p),
           "ui_profile": p.ui_profile.code()})
}

fn leaves(value: &Json) -> usize {
    match value {
        Json::Array(items) => items.iter().map(leaves).sum(),
        Json::Object(items) => items.values().map(leaves).sum(),
        _ => 1,
    }
}

#[tokio::test(flavor = "multi_thread")]
async fn every_principal_permission_and_zone_is_decided_as_in_python() {
    for mut world in worlds().await {
        populate(&world).await;
        let mut codes: Vec<String> = world
            .all::<Permission>()
            .await
            .into_iter()
            .map(|p| p.code)
            .collect();
        codes.extend(["".to_owned(), "no.such".to_owned(), "ZONE.READ".to_owned()]);
        let zones = [
            None,
            Some(1),
            Some(2),
            Some(3),
            Some(0),
            Some(-1),
            Some(4711),
        ];
        let expected = world.py("matrix", json!({"codes": codes, "zones": zones}));

        let mut compared = 0;
        let mut principals = Vec::new();
        for user in world.all::<User>().await {
            let mut tx = world.tx().await;
            let p = principal_for_user(&mut tx, &user).await.expect("user");
            principals.push((format!("user {}", user.id), p));
        }
        for token in world.all::<ApiToken>().await {
            let mut tx = world.tx().await;
            let p = principal_for_token(&mut tx, &token).await.expect("token");
            principals.push((format!("token {}", token.id), p));
        }
        assert_eq!(
            expected.as_object().expect("object").len(),
            principals.len()
        );
        assert_eq!(principals.len(), 7 + 6 * 7);
        for (name, p) in &principals {
            assert_eq!(described(p), expected[name]["principal"], "{name}");
            let mine = checks(&world, p, &codes, &zones).await;
            compared += leaves(&mine);
            for code in &codes {
                assert_eq!(mine[code], expected[name]["checks"][code], "{name} {code}");
            }
        }
        note(&format!(
            "{:?}: {} principals x {} permissions x {} zones, {compared} answers equal to Python",
            world.backend,
            principals.len(),
            codes.len(),
            zones.len()
        ));
        world.end().await;
    }
}

#[tokio::test(flavor = "multi_thread")]
async fn an_unknown_token_kind_has_no_permissions() {
    for world in worlds().await {
        let owner = world.user("a", &[("zone.read", None)]).await;
        let mut token = api_token(owner, "x");
        token.source = "new".into();
        token.id = world.insert(&token).await;
        world.grant_token(token.id, "zone.read", None).await;
        let mut tx = world.tx().await;
        let p = principal_for_token(&mut tx, &token)
            .await
            .expect("principal");
        assert!(p.grants.is_empty());
        token.source = "bearer".into();
        let p = principal_for_token(&mut tx, &token)
            .await
            .expect("principal");
        assert!(has_permission(&p, "zone.read", None));
    }
}

#[tokio::test(flavor = "multi_thread")]
async fn a_token_follows_what_happens_to_its_owner() {
    for world in worlds().await {
        let zone = world.zone("bad").await;
        let owner = world
            .user("a", &[("zone.read", None), ("setpoint.write", Some(zone))])
            .await;
        let id = world.insert(&api_token(owner, "x")).await;
        for code in ["zone.read", "setpoint.write"] {
            world.grant_token(id, code, Some(zone)).await;
        }
        let token = world.get::<ApiToken>(id).await;
        let held = async || {
            let mut tx = world.tx().await;
            principal_for_token(&mut tx, &token)
                .await
                .expect("principal")
                .grants
                .len()
        };
        assert_eq!(held().await, 2);
        world.change::<User>(owner, |u| u.is_active = false).await;
        assert_eq!(held().await, 0);
        world.change::<User>(owner, |u| u.is_active = true).await;
        assert_eq!(held().await, 2);
        // One of the two is taken from the owner: the token loses that one only.
        let lost = world.permission_id("setpoint.write").await;
        for row in world.all::<GroupPermission>().await {
            if row.permission_id == lost {
                let mut tx = world.tx().await;
                tx.delete(&row).await.expect("delete");
                tx.commit().await.expect("commit");
            }
        }
        assert_eq!(held().await, 1);
        let mut tx = world.tx().await;
        let membership = UserAccessGroup::new(
            owner,
            world.all::<UserAccessGroup>().await[0].access_group_id,
        );
        tx.delete(&membership).await.expect("delete");
        tx.commit().await.expect("commit");
        assert_eq!(held().await, 0);

        // The owner's row can be gone only behind the database's back.
        let mut orphan = token.clone();
        orphan.user_id = 4711;
        let mut tx = world.tx().await;
        let p = principal_for_token(&mut tx, &orphan)
            .await
            .expect("principal");
        assert!(p.grants.is_empty());
        assert_eq!(p.ui_profile, UiProfile::Admin);
    }
}

#[test]
fn areas_and_profiles_are_pythons() {
    let Some(interpreter) = python_interpreter() else {
        return;
    };
    let mut python = Python::start(&interpreter);
    let areas: Vec<Json> = PERMISSION_AREAS
        .iter()
        .map(|area| json!([area.title, area.detail, area.codes]))
        .collect();
    assert_eq!(json!(areas), python.call("permission_areas", Json::Null));

    let values = [
        json!("admin"),
        json!("tenant"),
        json!("TENANT"),
        json!(""),
        Json::Null,
    ];
    let mut cases = vec![json!([])];
    for a in &values {
        cases.push(json!([a]));
        for b in &values {
            cases.push(json!([a, b]));
            for c in &values {
                cases.push(json!([a, b, c]));
            }
        }
    }
    let mine: Vec<&str> = cases
        .iter()
        .map(|case| {
            let profiles = case.as_array().expect("list");
            UiProfile::combined(profiles.iter().map(|v| UiProfile::parse(v.as_str()))).code()
        })
        .collect();
    assert_eq!(json!(mine), python.call("combined_profiles", json!(cases)));
}

#[tokio::test(flavor = "multi_thread")]
async fn every_permission_of_the_database_is_in_exactly_one_area() {
    for world in worlds().await {
        let mut listed: Vec<&str> = PERMISSION_AREAS
            .iter()
            .flat_map(|a| a.codes)
            .copied()
            .collect();
        listed.sort_unstable();
        let mut known: Vec<String> = world
            .all::<Permission>()
            .await
            .into_iter()
            .map(|p| p.code)
            .collect();
        known.sort_unstable();
        assert_eq!(listed, known);
    }
}
