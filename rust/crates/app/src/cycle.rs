//! One control cycle in one transaction (`services/shadow_loop.run_cycle`).

use jiff::Timestamp;
use thermoctl_control::outcome::Outcome;
use thermoctl_control::solar::HourlyForecast;
use thermoctl_control::{Event, state::State, step};
use thermoctl_db::Tx;

use crate::error::{AppError, Result};
use crate::load::{self, LoadedConfiguration, LoadedState};
use crate::notices::{self, Dispatch, Notice};
use crate::persist;

pub struct Controlled {
    pub configuration: LoadedConfiguration,
    pub before: LoadedState,
    pub after: State,
    pub outcome: Outcome,
    pub failed_zones: Vec<i64>,
    /// Audited in this transaction, delivered after it.
    pub notices: Vec<Notice>,
    pub emergencies: Vec<Dispatch>,
}

/// Loads, decides and writes. Nothing is sent from here. `None` before the setup is finished.
pub async fn control(
    tx: &mut Tx<'_>,
    base_topic: &str,
    now: Timestamp,
    forecast: Option<Vec<HourlyForecast>>,
    in_flight: &dyn Fn(i64) -> bool,
) -> Result<Option<Controlled>> {
    let Some(configuration) = load::configuration(tx, base_topic).await? else {
        return Ok(None);
    };
    let mut before = load::state(tx, &configuration, now).await?;
    let state = std::mem::take(&mut before.state);
    let (after, outcome) = step(
        &configuration.configuration,
        state,
        &Event::Cycle { forecast },
        now,
    );
    let outcome = outcome.map_err(|rejected| AppError::data(rejected.to_string()))?;
    persist::zone_states(tx, &before, &after, &configuration.lookups, now).await?;
    let setting = Some(&configuration.setting);
    let notices_of_zones = notices::zone_notices(tx, &before.zone_states, setting).await?;
    let failed_zones = persist::decisions(tx, &configuration, &before, &after, &outcome).await?;
    let emergencies = notices::emergency_dispatches(tx, setting, in_flight).await?;
    Ok(Some(Controlled {
        configuration,
        before,
        after,
        outcome,
        failed_zones,
        notices: notices_of_zones,
        emergencies,
    }))
}
