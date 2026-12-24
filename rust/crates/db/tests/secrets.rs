//! What `Debug` shows of a row: never a password hash, a token or another stored secret.

mod common;

use common::registry;
use thermoctl_db::{Sql, Table, Value};

/// Kept beside the declarations on purpose: a column taken off a `secret()` list fails here.
const SECRETS: &[(&str, &str)] = &[
    ("user", "password_hash"),
    ("session", "token_hash"),
    ("api_token", "token_hash"),
    ("setup_token", "token_hash"),
    ("passkey_challenge", "challenge"),
    ("oauth_authorization_request", "request_hash"),
    ("oauth_authorization_request", "state"),
    ("oauth_authorization_code", "code_hash"),
    ("oauth_refresh_token", "token_hash"),
    ("setting", "notify_webhook"),
    ("setting", "notify_webhook_token"),
    ("setting", "meross_password"),
];

fn shown<T: Table + std::fmt::Debug>(out: &mut Vec<(&'static str, String)>) {
    let mut values: Vec<Value> = T::COLUMNS
        .iter()
        .map(|column| match column.sql {
            Sql::Integer => Value::Int(1),
            Sql::Boolean => Value::Bool(true),
            Sql::Float => Value::Float(1.0),
            Sql::Numeric(..) => Value::Decimal("1.0".parse().expect("decimal")),
            Sql::Varchar(_) | Sql::Text => Value::Text(format!("<<{}>>", column.name)),
            Sql::Date => Value::Date("2026-01-01".parse().expect("day")),
            Sql::DateTime | Sql::DateTimeMicro => {
                Value::DateTime("2026-01-01T00:00:00".parse().expect("instant"))
            }
        })
        .collect();
    let row = T::from_values(values.clone()).expect("row");
    let text = format!("{row:?}");
    values.retain(|value| matches!(value, Value::Text(_)));
    let listed = format!("{values:?}");
    assert!(!listed.contains("<<"), "{listed}");
    out.push((T::NAME, text));
}

#[test]
fn no_secret_column_is_printed() {
    let mut rows = Vec::new();
    thermoctl_db::for_each_table!(shown(&mut rows));
    assert_eq!(rows.len(), registry().len());
    for (table, column) in SECRETS {
        let (_, text) = rows
            .iter()
            .find(|(name, _)| name == table)
            .expect("table of the list");
        assert!(
            !text.contains(&format!("<<{column}>>")),
            "{table}.{column}: {text}"
        );
        assert!(text.contains("<redacted>"), "{table}: {text}");
    }
}
