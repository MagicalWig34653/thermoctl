//! Test entry: one cycle and one publication with a way out that stalls, so that the lead can
//! run out in the middle of it. `tests/cases/bolts.py` drives it.
//!
//! Arguments: `armed_at_startup` (true/false) and how long the first publication takes in ms.

use std::time::Duration;

use thermoctl_app::store::DbStore;
use thermoctl_db::Db;
use thermoctl_devices::publish::actuator::{
    Actuator, Link, MerossAnswer, MerossFault, Publication, SendError,
};
use thermoctl_devices::publish::store::Store;
use thermoctl_devices::publish::{self, Config, PublicationState};
use thermoctl_devices::pyjson::Json;

struct Recorder {
    stall: Duration,
    messages: Vec<String>,
    toggles: Vec<String>,
}

impl Actuator for Recorder {
    fn has_primary(&self) -> bool {
        true
    }
    fn external_generation(&self) -> Option<u64> {
        None
    }
    async fn publish(&mut self, _: Link, sent: Publication) -> Result<bool, SendError> {
        if self.messages.is_empty() {
            tokio::time::sleep(self.stall).await;
        }
        self.messages.push(sent.topic);
        Ok(true)
    }
    fn meross_available(&self) -> bool {
        true
    }
    fn meross_rejection(&self) -> Option<String> {
        None
    }
    async fn meross_toggle(&mut self, device: &str, _: Json) -> Result<MerossAnswer, MerossFault> {
        self.toggles.push(device.to_owned());
        Err(MerossFault {
            message: "recorded only".to_owned(),
            session: false,
        })
    }
    fn invalidate_meross(&mut self) {}
}

#[tokio::main(flavor = "current_thread")]
async fn main() -> Result<(), Box<dyn std::error::Error>> {
    let mut arguments = std::env::args().skip(1);
    let armed_at_startup = arguments.next().ok_or("armed_at_startup")?.parse()?;
    let stall = Duration::from_millis(arguments.next().ok_or("stall")?.parse()?);
    let db = Db::open(&std::env::var("THERMOCTL_DATABASE_URL")?).await?;
    thermoctl_app::process::apply_column_rounding(&db);
    let config = Config {
        prefix: "thermoctl".to_owned(),
        zigbee_base: "zigbee2mqtt".to_owned(),
        external_device_prefix: None,
        armed_at_startup,
    };
    let now = jiff::Timestamp::now();
    let mut tx = db.begin_for_writing().await?;
    thermoctl_app::cycle::control(&mut tx, &config.zigbee_base, now, None, &|_| false).await?;
    let mut store = DbStore::resume(&db, tx, &config.zigbee_base, "me");
    let mut recorder = Recorder {
        stall,
        messages: Vec::new(),
        toggles: Vec::new(),
    };
    publish::cycle(
        &mut store,
        &mut recorder,
        &mut PublicationState::default(),
        &config,
        now,
        "system",
    )
    .await
    .map_err(|error| error.to_string())?;
    store.commit().await?;
    println!(
        "@{}",
        serde_json::json!([recorder.messages, recorder.toggles])
    );
    Ok(())
}
