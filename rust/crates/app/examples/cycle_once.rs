//! Test entry: received messages, one control cycle and one publication against `THERMOCTL_DATABASE_URL` at the given moments.
//! `tests/cases/cycle.py` drives it beside the Python cycle.

use std::io::{BufRead, Write};

use thermoctl_app::commands;
use thermoctl_app::ingest::{Ingest, Source};
use thermoctl_app::store::DbStore;
use thermoctl_control::solar::HourlyForecast;
use thermoctl_db::Db;
use thermoctl_devices::publish::actuator::{
    Actuator, Link, MerossAnswer, MerossFault, Publication, SendError,
};
use thermoctl_devices::publish::store::Store;
use thermoctl_devices::publish::{self, Config, PublicationState};
use thermoctl_devices::pyjson::Json;

/// One message in its own transaction, routed as in the process. `false`: it was dropped.
async fn receive(
    db: &Db,
    ingest: &mut Ingest,
    topic: &str,
    payload: &[u8],
    now: jiff::Timestamp,
) -> Result<bool, thermoctl_db::Error> {
    let mut tx = db.begin_for_writing().await?;
    let done = if thermoctl_devices::commands::is_command(topic, "thermoctl") {
        commands::execute(&mut tx, "zigbee2mqtt", "thermoctl", topic, payload, now)
            .await
            .map(|_| ())
    } else {
        let source = Source {
            base: "zigbee2mqtt",
            device_names: None,
            device_prefix: "",
            retained: false,
        };
        ingest
            .process(&mut tx, "zigbee2mqtt", topic, payload, &source, now)
            .await
    };
    match done {
        Ok(()) => tx.commit().await.map(|()| true),
        Err(_) => tx.rollback().await.map(|()| false),
    }
}

/// Takes every message.
#[derive(Default)]
struct Recorder(Vec<serde_json::Value>);

impl Actuator for Recorder {
    fn has_primary(&self) -> bool {
        true
    }
    fn external_generation(&self) -> Option<u64> {
        None
    }
    async fn publish(&mut self, _: Link, sent: Publication) -> Result<bool, SendError> {
        self.0.push(serde_json::json!([
            sent.topic,
            sent.payload,
            sent.switches,
            sent.retained
        ]));
        Ok(true)
    }
    fn meross_available(&self) -> bool {
        false
    }
    fn meross_rejection(&self) -> Option<String> {
        None
    }
    async fn meross_toggle(&mut self, _: &str, _: Json) -> Result<MerossAnswer, MerossFault> {
        Err(MerossFault {
            message: "no sockets here".to_owned(),
            session: false,
        })
    }
    fn invalidate_meross(&mut self) {}
}

#[tokio::main]
async fn main() -> Result<(), Box<dyn std::error::Error>> {
    let db = Db::open(&std::env::var("THERMOCTL_DATABASE_URL")?).await?;
    thermoctl_control::storage::use_exact_columns(!db.is_sqlite());
    let mut lines = std::io::stdin().lock().lines();
    let mut out = std::io::stdout().lock();
    let holder = std::env::var("THERMOCTL_INSTANCE_ID")?;
    let config = Config {
        prefix: "thermoctl".to_owned(),
        zigbee_base: "zigbee2mqtt".to_owned(),
        external_device_prefix: None,
        armed_at_startup: true,
    };
    let mut published = PublicationState::default();
    let mut ingest = Ingest::default();
    // One request per line: {"now": .., "forecast": [..] | null, "reset": bool}
    while let Some(line) = lines.next().transpose()? {
        let request: serde_json::Value = serde_json::from_str(&line)?;
        let now = request["now"].as_str().ok_or("now")?.parse()?;
        let forecast: Option<Vec<HourlyForecast>> =
            serde_json::from_value(request["forecast"].clone())?;
        if request["reset"] == true {
            published = PublicationState::default();
            ingest = Ingest::default();
        }
        let mut dropped = 0;
        for message in request["messages"].as_array().into_iter().flatten() {
            let topic = message[0].as_str().ok_or("topic")?;
            let payload = message[1].as_str().ok_or("payload")?;
            if !receive(&db, &mut ingest, topic, payload.as_bytes(), now).await? {
                dropped += 1;
            }
        }
        let mut tx = db.begin_for_writing().await?;
        let answer =
            match thermoctl_app::cycle::control(&mut tx, "zigbee2mqtt", now, forecast, &|_| false)
                .await
            {
                Ok(_) => {
                    let mut store = DbStore::resume(&db, tx, "zigbee2mqtt", &holder);
                    let mut recorder = Recorder::default();
                    let report = publish::cycle(
                        &mut store,
                        &mut recorder,
                        &mut published,
                        &config,
                        now,
                        "system",
                    )
                    .await;
                    match report {
                        Ok(_) => {
                            store.commit().await?;
                            format!("ok {}", serde_json::json!([dropped, recorder.0]))
                        }
                        Err(error) => format!("error: {error}"),
                    }
                }
                Err(error) => {
                    tx.rollback().await?;
                    format!("error: {error}")
                }
            };
        writeln!(out, "@{answer}")?;
        out.flush()?;
    }
    Ok(())
}
