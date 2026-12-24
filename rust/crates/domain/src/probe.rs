//! The remote output test (`domain/control_probe.py`, `services/control_probe.py`): one
//! ordinary output on for at most five minutes.
//!
//! Starting one writes a `control_probe` row and an audit entry, nothing else. Only the
//! publication cycle turns the row into a switching command, through the same bolts as every
//! decision of the control.

use std::collections::{BTreeMap, BTreeSet};

use jiff::SignedDuration;
use jiff::civil::DateTime;
use thermoctl_auth::audit::{self, Entry};
use thermoctl_auth::authz;
use thermoctl_db::models::{
    ControlProbe, Device, DeviceCapability, DeviceCapabilityLink, DeviceRole, Integration,
    ShadowDecision, Zone, ZoneDevice, ZoneSensorFailureState,
};
use thermoctl_db::rules::{is_leader, lock_setting};
use thermoctl_db::{Cond, Op, Query, Tx, utcnow};
use thermoctl_devices::publish::rules::WIRED_INTEGRATIONS;

use crate::setup::setting;
use crate::{Actor, Error, Principal, Result};

const DURATION_SECONDS: i64 = 5 * 60;
const PAUSE_SECONDS: i64 = 10 * 60;
const RECOVERY_MARKER: &str = "notbetrieb_rueckkehr_start";
const PERSON_IN_SUMMARY: usize = 80;

/// What this process may do, decided when it started.
#[derive(Debug, Clone, Copy)]
pub struct Bolts<'a> {
    pub sending_allowed: bool,
    /// This process's name in the cluster.
    pub instance: &'a str,
}

#[derive(Debug, Clone)]
pub struct Start {
    pub rejection: Option<&'static str>,
    pub ends_at: Option<DateTime>,
}

#[derive(Debug, Clone)]
pub struct Status {
    pub outputs: Vec<i64>,
    pub active_output: Option<i64>,
    pub active_until: Option<DateTime>,
    pub last_switch: Option<String>,
}

/// Every output a probe may switch, by device id, with its zone. A device that is an output
/// of more than one zone is left out: "one output" would not be one zone's.
async fn outputs(tx: &mut Tx<'_>) -> Result<BTreeMap<i64, Zone>> {
    let actuator = tx
        .first(Query::<DeviceRole>::new().eq("code", "actuator"))
        .await?;
    let switch = tx
        .first(Query::<DeviceCapability>::new().eq("code", "switch"))
        .await?;
    let (Some(actuator), Some(switch)) = (actuator, switch) else {
        return Ok(BTreeMap::new());
    };
    let mut found: BTreeMap<i64, Zone> = BTreeMap::new();
    let mut shared = BTreeSet::new();
    for zone in tx.select(Query::<Zone>::new().ascending("id")).await? {
        let assignments = tx
            .select(
                Query::<ZoneDevice>::new()
                    .eq("zone_id", zone.id)
                    .eq("device_role_id", actuator.id)
                    .eq("thermostat_mode", "controlled"),
            )
            .await?;
        for assignment in assignments {
            let linked = tx
                .first(
                    Query::<DeviceCapabilityLink>::new()
                        .eq("device_id", assignment.device_id)
                        .eq("capability_id", switch.id),
                )
                .await?;
            if linked.is_none() {
                continue;
            }
            let device = tx
                .get::<Device>(assignment.device_id)
                .await?
                .ok_or(Error::Internal("an assignment without a device"))?;
            let integration = tx.get::<Integration>(device.integration_id).await?;
            if !integration.is_some_and(|i| WIRED_INTEGRATIONS.contains(&i.code.as_str())) {
                continue;
            }
            if found
                .get(&device.id)
                .is_some_and(|other| other.id != zone.id)
            {
                shared.insert(device.id);
            }
            found.insert(device.id, zone.clone());
        }
    }
    found.retain(|id, _| !shared.contains(id));
    Ok(found)
}

fn after(moment: DateTime, seconds: i64) -> Result<DateTime> {
    moment
        .checked_add(SignedDuration::from_secs(seconds))
        .map_err(|_| Error::Internal("a moment out of range"))
}

/// The state the control last decided for a zone and since when it has held, from its own
/// decisions (`shadow_run.previous_state`); `None` without any.
async fn previous_state(
    tx: &mut Tx<'_>,
    zone_id: i64,
    now: DateTime,
) -> Result<Option<(bool, i64)>> {
    let of_zone = || Query::<ShadowDecision>::new().eq("zone_id", zone_id);
    let newest_first =
        |query: Query<ShadowDecision>| query.descending("decided_at").descending("id").limit(1);
    let Some(newest) = tx.first(newest_first(of_zone())).await? else {
        return Ok(None);
    };
    let current = newest.would_heat;
    let boundary = tx
        .first(newest_first(of_zone().eq("would_heat", !current)))
        .await?;
    // A marker of a return from emergency operation that is newer than the last change
    // starts the run.
    let marker = tx
        .first(newest_first(of_zone().eq("outcome_code", RECOVERY_MARKER)))
        .await?
        .filter(|marker| {
            boundary
                .as_ref()
                .is_none_or(|b| (marker.decided_at, marker.id) > (b.decided_at, b.id))
        });
    let first = match marker {
        Some(marker) => marker,
        None => {
            let mut oldest = of_zone();
            if let Some(boundary) = &boundary {
                oldest = oldest
                    .ge("decided_at", boundary.decided_at)
                    .filter(Cond::Any(vec![
                        Cond::Compare("decided_at", Op::Gt, boundary.decided_at.into()),
                        Cond::Compare("id", Op::Gt, boundary.id.into()),
                    ]));
            }
            tx.first(oldest.ascending("decided_at").ascending("id").limit(1))
                .await?
                .ok_or(Error::Internal("a run of decisions without a start"))?
        }
    };
    Ok(Some((
        current,
        first.decided_at.duration_until(now).as_secs(),
    )))
}

/// The minimum on and off times of a zone, those of PI included.
async fn minimums(tx: &mut Tx<'_>, zone: &Zone) -> Result<(i64, i64)> {
    let defaults = setting(tx).await?;
    Ok((
        zone.min_on_seconds
            .unwrap_or(defaults.default_min_on_seconds)
            .max(zone.pi_min_on_seconds),
        zone.min_off_seconds
            .unwrap_or(defaults.default_min_off_seconds)
            .max(zone.pi_min_off_seconds),
    ))
}

/// Why the probe may not start, the first reason in a fixed order.
async fn refusal(
    tx: &mut Tx<'_>,
    bolts: Bolts<'_>,
    output: i64,
    zone: Option<&Zone>,
    now: DateTime,
) -> Result<Option<&'static str>> {
    let armed = setting(tx).await?.control_armed;
    if !(bolts.sending_allowed && armed && is_leader(tx, bolts.instance).await?) {
        return Ok(Some("trockenlauf"));
    }
    let Some(zone) = zone else {
        return Ok(Some("unbekannter_ausgang"));
    };
    let running = Query::<ControlProbe>::new()
        .le("started_at", now)
        .gt("ends_at", now)
        .limit(1);
    if tx.first(running).await?.is_some() {
        return Ok(Some("probe_laeuft"));
    }
    let ended = || Query::<ControlProbe>::new().le("ends_at", now);
    let last = tx.first(ended().descending("ends_at").limit(1)).await?;
    if let Some(last) = last
        && now < after(last.ends_at, PAUSE_SECONDS)?
    {
        return Ok(Some("pause"));
    }
    let failure = tx
        .first(Query::<ZoneSensorFailureState>::new().eq("zone_id", zone.id))
        .await?;
    if failure.is_some_and(|row| matches!(row.stage.as_str(), "notbetrieb" | "rueckkehrpruefung")) {
        return Ok(Some("notbetrieb"));
    }
    let Some((heating, held)) = previous_state(tx, zone.id, now).await? else {
        return Ok(Some("keine_entscheidung"));
    };
    if heating {
        return Ok(Some("bereits_an"));
    }
    let (min_on, min_off) = minimums(tx, zone).await?;
    if held < min_off {
        return Ok(Some("mindestdauer"));
    }
    // An earlier probe's switch-off, which the control's history does not know.
    let previous = tx
        .first(
            ended()
                .eq("device_id", output)
                .descending("ends_at")
                .descending("id")
                .limit(1),
        )
        .await?;
    if let Some(previous) = previous
        && previous.returned_heating != Some(true)
        && now < after(previous.returned_at.unwrap_or(previous.ends_at), min_off)?
    {
        return Ok(Some("mindestdauer"));
    }
    if min_on > DURATION_SECONDS {
        return Ok(Some("mindestdauer"));
    }
    Ok(None)
}

fn short(person: &str) -> String {
    if person.chars().count() <= PERSON_IN_SUMMARY {
        return person.to_owned();
    }
    let mut cut: String = person.chars().take(PERSON_IN_SUMMARY - 1).collect();
    cut.push('…');
    cut
}

/// Checks and, if admitted, records one probe. Both outcomes go into the audit log of the
/// zone. Needs `control.probe`; the caller keeps one start at a time in this process.
pub async fn start(
    tx: &mut Tx<'_>,
    actor: Actor<'_>,
    bolts: Bolts<'_>,
    output: i64,
    person: &str,
    grant_id: &str,
) -> Result<Start> {
    authz::require(actor.principal, "control.probe", None)?;
    // A number beyond i64 arrives clamped; Python fails on it when it queries with it.
    if output == i64::MAX {
        return Err(Error::Internal("output number out of range"));
    }
    // One start at a time across processes (MariaDB; SQLite has one writer anyway).
    lock_setting(tx).await?;
    let now = utcnow();
    let zone = outputs(tx).await?.remove(&output);
    let rejection = refusal(tx, bolts, output, zone.as_ref(), now).await?;
    let who = format!("Wartung: {}, Freigabe {grant_id}", short(person));
    let entry = |action, object_type, object_id: i64, summary| Entry {
        source: actor.source,
        action,
        object_type,
        object_id: Some(object_id.to_string()),
        summary,
        user_id: Some(actor.principal.user_id),
        token_id: actor.principal.token_id,
        detail: Some(format!("Person: {person}")),
    };
    if let Some(code) = rejection {
        let (object_type, object_id) = zone.map_or(("setting", 1), |zone| ("zone", zone.id));
        let summary = format!("Stellprobe für Ausgang {output} abgelehnt: {code} ({who})");
        audit::record(
            tx,
            entry("stellprobe_abgelehnt", object_type, object_id, summary),
        )
        .await?;
        return Ok(Start {
            rejection,
            ends_at: None,
        });
    }
    let zone = zone.ok_or(Error::Internal("admitted without a zone"))?;
    // Whole seconds: MariaDB keeps no fractions, so the deadline answered is the stored one.
    let started_at = now
        .with()
        .subsec_nanosecond(0)
        .build()
        .map_err(|_| Error::Internal("a moment out of range"))?;
    let ends_at = after(started_at, DURATION_SECONDS)?;
    let mut row = ControlProbe::new(started_at, ends_at, person.to_owned(), grant_id.to_owned());
    row.device_id = Some(output);
    row.zone_id = Some(zone.id);
    tx.insert(&row).await?;
    let summary = format!(
        "Stellprobe aus der Ferne: Ausgang {output} für höchstens {} Minuten an, danach wieder \
         Regelbetrieb ({who})",
        DURATION_SECONDS / 60
    );
    audit::record(tx, entry("stellprobe", "zone", zone.id, summary)).await?;
    Ok(Start {
        rejection: None,
        ends_at: Some(ends_at),
    })
}

/// The output numbers and the state of the latest probe; no reading, no name.
pub async fn status(tx: &mut Tx<'_>, principal: &Principal) -> Result<Status> {
    authz::require(principal, "control.probe", None)?;
    let now = utcnow();
    let latest = tx
        .first(
            Query::<ControlProbe>::new()
                .le("started_at", now)
                .descending("started_at")
                .descending("id")
                .limit(1),
        )
        .await?;
    let active = latest.as_ref().filter(|row| row.ends_at > now);
    Ok(Status {
        outputs: outputs(tx).await?.into_keys().collect(),
        active_output: active.and_then(|row| row.device_id),
        active_until: active.map(|row| row.ends_at),
        last_switch: latest.map(|row| {
            row.switch_outcome
                .filter(|outcome| !outcome.is_empty())
                .unwrap_or_else(|| "pending".to_owned())
        }),
    })
}
