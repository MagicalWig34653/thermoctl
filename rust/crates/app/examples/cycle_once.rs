//! Test entry: one control cycle against `THERMOCTL_DATABASE_URL` at the given moments.
//! `tests/cases/cycle.py` drives it beside the Python cycle.

use std::io::{BufRead, Write};

use thermoctl_control::solar::HourlyForecast;
use thermoctl_db::Db;

#[tokio::main]
async fn main() -> Result<(), Box<dyn std::error::Error>> {
    let db = Db::open(&std::env::var("THERMOCTL_DATABASE_URL")?).await?;
    let mut lines = std::io::stdin().lock().lines();
    let mut out = std::io::stdout().lock();
    // One request per line: {"now": .., "forecast": [..] | null}
    while let Some(line) = lines.next().transpose()? {
        let request: serde_json::Value = serde_json::from_str(&line)?;
        let now = request["now"].as_str().ok_or("now")?.parse()?;
        let forecast: Option<Vec<HourlyForecast>> =
            serde_json::from_value(request["forecast"].clone())?;
        let mut tx = db.begin_for_writing().await?;
        let answer =
            match thermoctl_app::cycle::control(&mut tx, "zigbee2mqtt", now, forecast, &|_| false)
                .await
            {
                Ok(_) => {
                    tx.commit().await?;
                    "ok".to_owned()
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
