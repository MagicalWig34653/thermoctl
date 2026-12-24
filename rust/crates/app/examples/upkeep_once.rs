//! Test entry: the daily clean-up, the Meross reconciliation and one notice delivery against
//! `THERMOCTL_DATABASE_URL`. `tests/cases/upkeep.py` drives it beside Python.

use std::io::{BufRead, Write};

use thermoctl_app::config::Config;
use thermoctl_app::{meross, retention, webhook};
use thermoctl_db::Db;
use thermoctl_devices::meross::CloudDevice;
use thermoctl_devices::notification::Notice;

fn text(value: &serde_json::Value) -> Result<String, &'static str> {
    value.as_str().map(str::to_owned).ok_or("text")
}

#[tokio::main]
async fn main() -> Result<(), Box<dyn std::error::Error>> {
    let url = std::env::var("THERMOCTL_DATABASE_URL")?;
    let db = Db::open(&url).await?;
    let mut lines = std::io::stdin().lock().lines();
    let mut out = std::io::stdout().lock();
    while let Some(line) = lines.next().transpose()? {
        let request: serde_json::Value = serde_json::from_str(&line)?;
        let answer = match request["op"].as_str() {
            Some("retention") => {
                let now = text(&request["now"])?.parse()?;
                let mut tx = db.begin_for_writing().await?;
                retention::run(&mut tx, now).await?;
                tx.commit().await?;
                serde_json::Value::Null
            }
            Some("meross") => {
                let now = text(&request["now"])?.parse()?;
                let mut found = Vec::new();
                for device in request["devices"].as_array().ok_or("devices")? {
                    found.push(CloudDevice {
                        uuid: text(&device["uuid"])?,
                        name: text(&device["name"])?,
                        model: text(&device["model"])?,
                        online: device["online"].as_bool().ok_or("online")?,
                        channels: usize::try_from(device["channels"].as_u64().ok_or("channels")?)?,
                    });
                }
                let mut tx = db.begin_for_writing().await?;
                let new = meross::save_devices(&mut tx, &found, now).await?;
                tx.commit().await?;
                new.into()
            }
            Some("notice") => {
                let mut vars = vec![
                    ("THERMOCTL_DATABASE_URL".to_owned(), url.clone()),
                    ("THERMOCTL_SECRET_KEY".to_owned(), "x".repeat(48)),
                ];
                for (name, value) in [
                    ("THERMOCTL_NOTIFY_WEBHOOK", &request["env_url"]),
                    ("THERMOCTL_NOTIFY_WEBHOOK_TOKEN", &request["env_token"]),
                ] {
                    if let Some(value) = value.as_str() {
                        vars.push((name.to_owned(), value.to_owned()));
                    }
                }
                let config = Config::from_vars(vars, None)?;
                let notice = Notice {
                    key: text(&request["key"])?,
                    severity: text(&request["severity"])?,
                    title: text(&request["title"])?,
                    text: text(&request["text"])?,
                };
                webhook::deliver(&db, &config, &notice).await?.into()
            }
            _ => return Err("op".into()),
        };
        writeln!(out, "@{answer}")?;
        out.flush()?;
    }
    Ok(())
}
