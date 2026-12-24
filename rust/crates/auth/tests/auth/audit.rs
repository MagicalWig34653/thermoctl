use serde_json::{Value as Json, json};
use thermoctl_auth::audit::{Entry, record};
use thermoctl_db::models::AuditEvent;

use crate::common::{api_token, worlds};

#[tokio::test(flavor = "multi_thread")]
async fn an_entry_has_the_same_fields_as_pythons() {
    for mut world in worlds().await {
        let user = world.user("a", &[]).await;
        let token = world.insert(&api_token(user, "x")).await;
        let mut tx = world.tx().await;
        let entry = Entry {
            source: "web",
            action: "x.done",
            object_type: "thing",
            object_id: Some("7".to_owned()),
            summary: "Ding 'ä' geändert".to_owned(),
            user_id: Some(user),
            token_id: Some(token),
            detail: Some("alt: -; neu: b".to_owned()),
        };
        record(&mut tx, entry).await.expect("entry");
        let entry = Entry {
            source: "mcp",
            action: "x.done",
            object_type: "thing",
            summary: "s".to_owned(),
            ..Entry::default()
        };
        record(&mut tx, entry).await.expect("entry");
        tx.commit().await.expect("commit");
        world.py(
            "record",
            json!({"source": "web", "action": "x.done", "object_type": "thing",
            "object_id": "7", "summary": "Ding 'ä' geändert", "user_id": user, "token_id": token,
            "detail": "alt: -; neu: b"}),
        );
        world.py(
            "record",
            json!({"source": "mcp", "action": "x.done", "object_type": "thing", "summary": "s"}),
        );

        let lines = world.audit().await;
        assert_eq!(lines[0], lines[2]);
        assert_eq!(lines[1], lines[3]);
        assert_eq!((lines[1].source.as_str(), lines[1].user_id), ("mcp", None));
        let rows = world.python_rows("audit_event");
        assert_ne!(rows[0]["occurred_at"], Json::Null);
        world.end().await;
    }
}

#[tokio::test(flavor = "multi_thread")]
async fn an_unknown_source_is_refused_and_named() {
    for mut world in worlds().await {
        let mut tx = world.tx().await;
        let entry = Entry {
            source: "wbe",
            action: "a",
            object_type: "b",
            ..Entry::default()
        };
        let mine = record(&mut tx, entry).await.unwrap_err().to_string();
        tx.commit().await.expect("commit");
        let theirs = world.ask(
            "record",
            json!({"source": "wbe", "action": "a", "object_type": "b", "summary": ""}),
        );
        assert_eq!(theirs, Err(("ValueError".to_owned(), mine)));
        assert!(world.all::<AuditEvent>().await.is_empty());
        world.end().await;
    }
}
