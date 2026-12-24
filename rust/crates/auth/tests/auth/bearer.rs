//! Every kind and state of a token at every entrance, compared with Python's application.

use serde_json::json;
use thermoctl_auth::Error;
use thermoctl_auth::bearer::{Entrance, McpGate, mcp, rest};
use thermoctl_auth::secret::Token;
use thermoctl_auth::tokens::issue_token;
use thermoctl_db::models::{ApiToken, User};
use thermoctl_db::utcnow;

use crate::common::{World, logged, note, worlds};

fn gate() -> McpGate {
    McpGate {
        resource_metadata_url: "https://heating.example/.well-known/oauth-protected-resource/mcp"
            .into(),
        allowed_origin: "https://heating.example".into(),
    }
}

/// Name and plaintext of a token in every state.
async fn tokens(world: &World) -> Vec<(&'static str, String)> {
    let user = world.user("a", &[("zone.read", None)]).await;
    let mut tokens = Vec::new();
    for name in [
        "bearer",
        "kiosk",
        "oauth",
        "revoked",
        "expired",
        "unknown source",
        "inactive owner",
    ] {
        let owner = if name == "inactive owner" {
            let id = world.user("b", &[("zone.read", None)]).await;
            world.get::<User>(id).await
        } else {
            world.get::<User>(user).await
        };
        let mut tx = world.tx().await;
        let grants = [("zone.read".to_owned(), None)];
        let (row, plaintext) = issue_token(&mut tx, &owner, name, &grants, None, name == "kiosk")
            .await
            .expect("token");
        tx.commit().await.expect("commit");
        world
            .change::<ApiToken>(row.id, |row| match name {
                "oauth" => row.source = "oauth".into(),
                "unknown source" => row.source = "future".into(),
                "revoked" => row.revoked_at = Some(utcnow()),
                "expired" => row.expires_at = Some(utcnow()),
                _ => {}
            })
            .await;
        if name == "inactive owner" {
            world
                .change::<User>(owner.id, |user| user.is_active = false)
                .await;
        }
        tokens.push((name, plaintext.expose().to_owned()));
    }
    tokens.push(("nonsense", "nonsense".to_owned()));
    let (_, good) = tokens[0].clone();
    tokens.push(("altered", format!("{}x", good)));
    tokens
}

#[tokio::test(flavor = "multi_thread")]
async fn rest_and_mcp_accept_exactly_their_tokens() {
    for mut world in worlds().await {
        let mut compared = 0;
        for (name, plaintext) in tokens(&world).await {
            // REST
            let header = format!("Bearer {plaintext}");
            let mut tx = world.tx().await;
            let mine = rest(&mut tx, Some(&header)).await;
            tx.commit().await.expect("commit");
            let theirs = world.web(json!({"method": "GET", "path": "/api/v1/zones",
                "headers": [["authorization", header]]}));
            match mine {
                Ok((row, principal)) => {
                    // The token of an inactive owner opens the door, but there is nothing behind it.
                    assert!(["bearer", "inactive owner"].contains(&name), "{name}");
                    assert_eq!(theirs.status, 200, "{name}");
                    assert_eq!(principal.grants.is_empty(), name == "inactive owner");
                    assert_eq!(principal.token_id, Some(row.id));
                }
                Err(Error::InvalidToken(text)) if name != "unknown source" => {
                    assert_eq!(
                        (theirs.status, &theirs.json()["detail"]),
                        (401, &json!(text)),
                        "{name}"
                    );
                }
                Err(Error::InvalidToken(_)) => {}
                Err(other) => panic!("{other}"),
            }

            // MCP over HTTP: whoever gets in is answered by the protocol, not by the gate.
            let theirs = world.web(
                json!({"method": "GET", "path": "/mcp", "headers": [["authorization", header]]}),
            );
            let entrance = gate()
                .enter(&world.db, None, Some(&header))
                .await
                .expect("decided");
            let mut tx = world.tx().await;
            let tool = mcp(&mut tx, &Token::new(plaintext.clone())).await;
            tx.rollback().await.expect("end");
            match entrance {
                Entrance::Open { token, key_prefix } => {
                    assert!(
                        ["bearer", "oauth", "inactive owner"].contains(&name),
                        "{name}"
                    );
                    assert_ne!(theirs.status, 401);
                    assert_eq!(token.expose(), plaintext);
                    assert_eq!(Some(key_prefix.as_str()), plaintext.split('_').nth(1));
                    tool.expect("accepted by the tools too");
                }
                Entrance::Refused(reply) => {
                    if name != "unknown source" {
                        theirs.same_as(
                            &reply,
                            &["Content-Type", "Cache-Control", "WWW-Authenticate"],
                            name,
                        );
                    }
                    assert!(
                        !reply
                            .headers
                            .iter()
                            .any(|(_, value)| value.contains(&plaintext))
                    );
                    let expected = if name == "kiosk" {
                        "Kiosk-Token sind nur an der Kioskoberflaeche gueltig"
                    } else {
                        "Ungueltiges oder nicht mehr gueltiges MCP-Token"
                    };
                    assert_eq!(
                        tool.map(|_| ()),
                        Err(Error::InvalidToken(expected)),
                        "{name}"
                    );
                }
            }
            compared += 2;
        }
        note(&format!(
            "{:?}: {compared} uses of tokens answered as in Python",
            world.backend
        ));
        world.end().await;
    }
}

#[tokio::test]
async fn the_header_and_the_origin_are_judged_as_in_python() {
    for mut world in worlds().await {
        let (_, good) = tokens(&world).await.remove(0);
        let headers = [
            None,
            Some(String::new()),
            Some("Bearer".into()),
            Some("Bearer ".into()),
            Some("Bearer  ".into()),
            Some(good.clone()),
            Some(format!("Basic {good}")),
            Some(format!("bearer {good}")),
            Some(format!("BEARER   {good} ")),
            Some(format!("Bearer\t{good}")),
            Some(format!("Bearer {good} x")),
            Some(format!("Bearer Bearer {good}")),
        ];
        let origins = [
            None,
            Some("https://heating.example"),
            Some("https://heating.example:443"),
            Some("http://heating.example"),
            Some("https://evil.example"),
            Some("null"),
            Some("HTTPS://heating.example"),
        ];
        let mut opened = 0;
        for header in &headers {
            let sent: Vec<_> = header
                .iter()
                .map(|value| ("authorization", value.as_str()))
                .collect();
            let theirs =
                world.web(json!({"method": "GET", "path": "/api/v1/zones", "headers": sent}));
            let mut tx = world.tx().await;
            let mine = rest(&mut tx, header.as_deref()).await;
            tx.commit().await.expect("commit");
            assert_eq!(mine.is_ok(), theirs.status == 200, "{header:?}");
            for origin in origins {
                let mut sent = sent.clone();
                sent.extend(origin.map(|origin| ("origin", origin)));
                let theirs = world.web(json!({"method": "GET", "path": "/mcp", "headers": sent}));
                match gate()
                    .enter(&world.db, origin, header.as_deref())
                    .await
                    .expect("decided")
                {
                    Entrance::Open { .. } => {
                        opened += 1;
                        assert!(
                            ![401, 403].contains(&theirs.status),
                            "{header:?} {origin:?} {theirs:?}"
                        );
                    }
                    Entrance::Refused(reply) => theirs.same_as(
                        &reply,
                        &["Content-Type", "Cache-Control", "WWW-Authenticate"],
                        &format!("{header:?} {origin:?}"),
                    ),
                }
            }
        }
        assert_eq!(opened, 4);
        world.end().await;
    }
}

#[tokio::test]
async fn refusals_are_logged_without_the_token() {
    for world in worlds().await {
        let all = tokens(&world).await;
        let ((), lines) = logged(async {
            for (_, plaintext) in &all {
                let header = format!("Bearer {plaintext}");
                for origin in [None, Some("https://evil.example")] {
                    gate()
                        .enter(&world.db, origin, Some(&header))
                        .await
                        .expect("decided");
                }
            }
        })
        .await;
        assert_eq!(lines.len(), all.len() * 2);
        assert_eq!(lines[1]["origin"], "https://evil.example");
        let text = format!("{lines:?}");
        for (_, plaintext) in &all[..7] {
            assert!(!text.contains(plaintext.splitn(3, '_').nth(2).expect("secret")));
        }
    }
}
