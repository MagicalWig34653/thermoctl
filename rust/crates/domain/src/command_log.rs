//! The log of actuator commands (`domain/device_commands.py`), with the emergency decisions and
//! the changes of the solar setback (`domain/solar_setback_log.py`) merged in.

use std::collections::BTreeMap;

use jiff::civil::DateTime;
use jiff::{SignedDuration, Span};
use thermoctl_auth::authz::{self, Scope};
use thermoctl_control::text::{difference_with, temperature};
use thermoctl_db::models::{
    ActorSource, ActuatorDecision, CommandOutcome, DeviceCommand, ShadowDecision, Zone, ZoneDevice,
};
use thermoctl_db::{Cond, Op, Query, Tx};
use thermoctl_types::Decimal;

use crate::{Error, Principal, Result};

pub const DEFAULT_LIMIT: i64 = 100;
const MAX_LIMIT: i64 = 500;
/// How much of the decision log is read at once.
const CHUNK_DAYS: i64 = 7;

#[derive(Debug, Clone)]
pub struct Entry {
    pub id: i64,
    /// Naive UTC.
    pub sent_at: DateTime,
    pub source: String,
    pub zone_name: String,
    pub device_name: String,
    pub command: String,
    pub payload: String,
    pub outcome: String,
    pub error: Option<String>,
    pub reason: Option<String>,
    pub entry_kind: &'static str,
    pub simulated: bool,
}

#[derive(Debug, Default)]
pub struct Filter {
    pub zone_name: Option<String>,
    pub from_at: Option<DateTime>,
    pub to_at: Option<DateTime>,
    pub outcome: Option<String>,
}

/// Who may read which zones' entries; `None` is the whole plant.
pub fn scope(principal: &Principal) -> Result<Option<Vec<i64>>> {
    Ok(match authz::require_scope(principal, "audit.read")? {
        Scope::Plant => None,
        Scope::Zones(ids) => Some(ids.into_iter().collect()),
    })
}

pub fn check_limit(limit: i64) -> Result<()> {
    if (1..=MAX_LIMIT).contains(&limit) {
        return Ok(());
    }
    Err(Error::invalid(
        "limit",
        format!("limit muss zwischen 1 und {MAX_LIMIT} liegen"),
    ))
}

/// Newest first, at most `limit` entries. `zone_ids` comes from [`scope`].
pub async fn list(
    tx: &mut Tx<'_>,
    zone_ids: Option<&[i64]>,
    filter: &Filter,
    limit: i64,
) -> Result<Vec<Entry>> {
    check_limit(limit)?;
    let fetch = u32::try_from(limit).map_err(|_| Error::Internal("limit out of range"))?;
    let zone_name = filter.zone_name.as_deref().filter(|name| !name.is_empty());
    let outcome = filter.outcome.as_deref().filter(|code| !code.is_empty());
    // A scope without any zone shows nothing.
    if zone_ids.is_some_and(<[i64]>::is_empty) {
        return Ok(Vec::new());
    }
    let mut entries = commands(tx, zone_ids, filter, zone_name, outcome, fetch).await?;
    if outcome.is_none() {
        entries.extend(decisions(tx, zone_ids, filter, zone_name, fetch).await?);
        entries.extend(setbacks(tx, zone_ids, filter, zone_name, fetch).await?);
    }
    entries.sort_by_key(|entry| std::cmp::Reverse((entry.sent_at, entry.id)));
    entries.truncate(fetch as usize);
    Ok(entries)
}

async fn commands(
    tx: &mut Tx<'_>,
    zone_ids: Option<&[i64]>,
    filter: &Filter,
    zone_name: Option<&str>,
    outcome: Option<&str>,
    fetch: u32,
) -> Result<Vec<Entry>> {
    let sources: BTreeMap<i64, String> = tx
        .select(Query::<ActorSource>::new())
        .await?
        .into_iter()
        .map(|row| (row.id, row.code))
        .collect();
    let outcomes: BTreeMap<i64, String> = tx
        .select(Query::<CommandOutcome>::new())
        .await?
        .into_iter()
        .map(|row| (row.id, row.code))
        .collect();
    let mut query = Query::<DeviceCommand>::new();
    if let Some(ids) = zone_ids {
        query = query.one_of("zone_id", ids.to_vec());
    }
    if let Some(name) = zone_name {
        query = query.eq("zone_name", name);
    }
    if let Some(from) = filter.from_at {
        query = query.ge("sent_at", from);
    }
    if let Some(to) = filter.to_at {
        query = query.le("sent_at", to);
    }
    if let Some(wanted) = outcome {
        let Some(id) = outcomes
            .iter()
            .find(|(_, code)| *code == wanted)
            .map(|(id, _)| *id)
        else {
            return Ok(Vec::new());
        };
        query = query.eq("outcome_id", id);
    }
    let query = query.descending("sent_at").descending("id").limit(fetch);
    let rows = tx.select(query).await?;
    Ok(rows
        .into_iter()
        .filter_map(|row| {
            Some(Entry {
                id: row.id,
                sent_at: row.sent_at,
                source: sources.get(&row.source_id)?.clone(),
                zone_name: row.zone_name,
                device_name: row.device_name,
                command: row.command,
                payload: row.payload,
                outcome: outcomes.get(&row.outcome_id)?.clone(),
                error: row.error,
                reason: row.reason,
                entry_kind: "befehl",
                simulated: false,
            })
        })
        .collect())
}

/// Emergency decisions; the routine ones of every cycle are left out.
async fn decisions(
    tx: &mut Tx<'_>,
    zone_ids: Option<&[i64]>,
    filter: &Filter,
    zone_name: Option<&str>,
    fetch: u32,
) -> Result<Vec<Entry>> {
    let mut query = Query::<ActuatorDecision>::new().ne("action", "normal");
    if let Some(ids) = zone_ids {
        let assignments: Vec<i64> = tx
            .select(Query::<ZoneDevice>::new().one_of("zone_id", ids.to_vec()))
            .await?
            .into_iter()
            .map(|row| row.id)
            .collect();
        if assignments.is_empty() {
            return Ok(Vec::new());
        }
        query = query.one_of("zone_device_id", assignments);
    }
    if let Some(name) = zone_name {
        query = query.eq("zone_name", name);
    }
    if let Some(from) = filter.from_at {
        query = query.ge("decided_at", from);
    }
    if let Some(to) = filter.to_at {
        query = query.le("decided_at", to);
    }
    let query = query.descending("decided_at").descending("id").limit(fetch);
    Ok(tx
        .select(query)
        .await?
        .into_iter()
        .map(|row| Entry {
            id: row.id,
            sent_at: row.decided_at,
            source: "regelung".to_owned(),
            zone_name: row.zone_name,
            device_name: row.device_name,
            command: row.action,
            payload: String::new(),
            outcome: row.reason_code,
            error: None,
            reason: Some(row.reason),
            entry_kind: "entscheidung",
            simulated: row.simulated,
        })
        .collect())
}

/// Entries for the cycles in which a zone's solar setback began, changed or ended.
async fn setbacks(
    tx: &mut Tx<'_>,
    zone_ids: Option<&[i64]>,
    filter: &Filter,
    zone_name: Option<&str>,
    fetch: u32,
) -> Result<Vec<Entry>> {
    let mut query = Query::<Zone>::new();
    if let Some(ids) = zone_ids {
        query = query.one_of("id", ids.to_vec());
    }
    if let Some(name) = zone_name {
        query = query.filter(Cond::Any(vec![
            Cond::Compare("name", Op::Eq, name.into()),
            Cond::Compare("display_name", Op::Eq, name.into()),
        ]));
    }
    let mut found = Vec::new();
    for zone in tx.select(query).await? {
        found.extend(zone_setbacks(tx, &zone, filter, fetch).await?);
    }
    found.sort_by_key(|entry| std::cmp::Reverse((entry.sent_at, entry.id)));
    found.truncate(fetch as usize);
    Ok(found)
}

fn later(moment: DateTime) -> Result<DateTime> {
    moment
        .checked_add(SignedDuration::from_micros(1))
        .map_err(|_| Error::Internal("a moment at the end of time"))
}

async fn zone_setbacks(
    tx: &mut Tx<'_>,
    zone: &Zone,
    filter: &Filter,
    fetch: u32,
) -> Result<Vec<Entry>> {
    let of_zone = || Query::<ShadowDecision>::new().eq("zone_id", zone.id);
    // Without any setback there is nothing to read.
    let set_back = || of_zone().not_null("solar_setback_k");
    let Some(first) = tx
        .first(set_back().ascending("decided_at").limit(1))
        .await?
    else {
        return Ok(Vec::new());
    };
    let Some(last) = tx
        .first(set_back().descending("decided_at").limit(1))
        .await?
    else {
        return Ok(Vec::new());
    };
    let told = || of_zone().not_null("scheduled_setpoint_c");
    let end = tx
        .first(
            told()
                .gt("decided_at", last.decided_at)
                .ascending("decided_at")
                .limit(1),
        )
        .await?;
    let mut upper = later(end.map_or(last.decided_at, |row| row.decided_at))?;
    if let Some(to) = filter.to_at {
        upper = upper.min(later(to)?);
    }
    let floor = filter
        .from_at
        .map_or(first.decided_at, |from| from.max(first.decided_at));

    let mut found: Vec<Entry> = Vec::new();
    while upper > floor && found.len() < fetch as usize {
        let lower = upper
            .checked_sub(Span::new().hours(CHUNK_DAYS * 24))
            .map_or(floor, |start| start.max(floor));
        // The row before the chunk, only to compare with.
        let mut previous = None;
        if lower > first.decided_at {
            previous = tx
                .first(
                    told()
                        .ge("decided_at", first.decided_at)
                        .lt("decided_at", lower)
                        .descending("decided_at")
                        .descending("id")
                        .limit(1),
                )
                .await?
                .map(|row| row.solar_setback_k);
        }
        let rows = tx
            .select(
                told()
                    .ge("decided_at", lower)
                    .lt("decided_at", upper)
                    .ascending("decided_at")
                    .ascending("id"),
            )
            .await?;
        for row in rows {
            let before: Option<Decimal> = previous.flatten();
            if before != row.solar_setback_k {
                found.push(transition(zone, &row, before)?);
            }
            previous = Some(row.solar_setback_k);
        }
        upper = lower;
    }
    Ok(found)
}

fn transition(zone: &Zone, row: &ShadowDecision, previous: Option<Decimal>) -> Result<Entry> {
    let amount = |value: Decimal| difference_with(-value, 1);
    let situation = match (row.scheduled_setpoint_c, row.setpoint_c) {
        (Some(scheduled), Some(effective)) => format!(
            ": Sollwert vor Absenkung {}, wirksam {}",
            temperature(scheduled),
            temperature(effective)
        ),
        _ => String::new(),
    };
    let (kind, text) = match (previous, row.solar_setback_k) {
        (_, None) => (
            "ende",
            row.setpoint_c.map_or_else(
                || "Sonnenabsenkung beendet.".to_owned(),
                |effective| {
                    format!(
                        "Sonnenabsenkung beendet: wirksam wieder {}",
                        temperature(effective)
                    )
                },
            ),
        ),
        (None, Some(k)) => (
            "beginn",
            format!("Sonnenabsenkung {}{situation}", amount(k)),
        ),
        (Some(before), Some(k)) => (
            "aenderung",
            format!(
                "Sonnenabsenkung geändert auf {} (vorher {}){situation}",
                amount(k),
                amount(before)
            ),
        ),
    };
    Ok(Entry {
        id: row.id,
        sent_at: row.decided_at,
        source: "sonnenabsenkung".to_owned(),
        zone_name: zone.name.clone(),
        device_name: String::new(),
        command: "sonnenabsenkung".to_owned(),
        payload: String::new(),
        outcome: format!("absenkung_{kind}"),
        error: None,
        reason: Some(text),
        entry_kind: "absenkung",
        simulated: false,
    })
}
