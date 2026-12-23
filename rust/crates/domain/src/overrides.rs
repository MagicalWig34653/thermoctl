//! Overrides, the pulled-forward schedule point and the vacation (`domain/schedule.py`,
//! `domain/remote_control.py`).

use jiff::civil::{Date, DateTime};
use jiff::{SignedDuration, ToSpan};
use thermoctl_auth::audit::{self, Entry};
use thermoctl_auth::authz;
use thermoctl_control::schedule::{current_point, local_day_start, schedule_clock};
use thermoctl_db::models::{
    ActorSource, OperatingMode, SetpointMode, Vacation, Zone, ZoneOverride, ZoneSensorFailureState,
};
use thermoctl_db::{Query, Tx, naive_utc, utcnow};
use thermoctl_devices::remote;
use thermoctl_types::Decimal;

use crate::modes::{check_temperature, temperature_for};
use crate::schedule::{points, rules_points};
use crate::setup::{setting, time_zone};
use crate::time::{instant, next_switch, week_minute};
use crate::zones;
use crate::{Actor, Error, Principal, Result};

/// How long an override runs.
#[derive(Debug, Clone, Copy)]
pub struct Duration {
    pub minutes: Option<i64>,
    /// Wins over `minutes`.
    pub until_next_switch: bool,
}

async fn source_id(tx: &mut Tx<'_>, code: &str) -> Result<i64> {
    let query = Query::<ActorSource>::new().eq("code", code);
    tx.first(query)
        .await?
        .map(|row| row.id)
        .ok_or(Error::Internal("unknown source"))
}

/// `end_of_next_switch`: `None` without a schedule.
pub(crate) async fn end_of_next_switch(
    tx: &mut Tx<'_>,
    zone_id: i64,
    now: DateTime,
) -> Result<Option<DateTime>> {
    let timezone = setting(tx).await?.timezone;
    let minutes: Vec<i64> = points(tx, zone_id)
        .await?
        .iter()
        .map(|point| week_minute(point.weekday, point.minute_of_day))
        .collect();
    if minutes.is_empty() {
        return Ok(None);
    }
    next_switch(&minutes, now, &time_zone(&timezone)?)
}

/// The one place an override is written. `now` is when it starts.
pub(crate) async fn write(
    tx: &mut Tx<'_>,
    actor: Actor<'_>,
    zone_id: i64,
    temperature: Decimal,
    now: DateTime,
    ends_at: Option<DateTime>,
) -> Result<ZoneOverride> {
    let temperature = check_temperature(temperature)?;
    let source = source_id(tx, actor.source).await?;
    let mut row = ZoneOverride::new(zone_id, now, source);
    row.temperature_c = Some(temperature);
    row.ends_at = ends_at;
    row.created_by_user_id = Some(actor.principal.user_id);
    row.created_by_token_id = actor.principal.token_id;
    row.id = tx.insert(&row).await?;
    Ok(row)
}

pub async fn create(
    tx: &mut Tx<'_>,
    actor: Actor<'_>,
    zone_id: i64,
    temperature: Decimal,
    duration: Duration,
) -> Result<ZoneOverride> {
    zones::visible(tx, actor.principal, zone_id).await?;
    authz::require(actor.principal, "override.create", Some(zone_id))?;
    let now = utcnow();
    let mut ends_at = match duration.minutes {
        Some(minutes) if minutes != 0 => Some(
            minutes
                .checked_mul(60)
                .and_then(|seconds| now.checked_add(SignedDuration::from_secs(seconds)).ok())
                .ok_or(Error::Internal("moment out of range"))?,
        ),
        _ => None,
    };
    if duration.until_next_switch {
        ends_at = end_of_next_switch(tx, zone_id, utcnow()).await?;
    }
    write(tx, actor, zone_id, temperature, utcnow(), ends_at).await
}

/// The override in effect: the latest created among those running.
pub(crate) async fn running(
    tx: &mut Tx<'_>,
    zone_id: i64,
    now: DateTime,
) -> Result<Option<ZoneOverride>> {
    let query = Query::<ZoneOverride>::new()
        .eq("zone_id", zone_id)
        .is_null("cancelled_at")
        .le("starts_at", now)
        .descending("created_at")
        .descending("id");
    let rows = tx.select(query).await?;
    Ok(rows
        .into_iter()
        .find(|row| row.ends_at.is_none_or(|ends_at| ends_at > now)))
}

/// Ends the running override; without one, nothing changes.
pub async fn cancel(tx: &mut Tx<'_>, principal: &Principal, zone_id: i64) -> Result<()> {
    zones::visible(tx, principal, zone_id).await?;
    authz::require(principal, "override.cancel", Some(zone_id))?;
    let now = utcnow();
    if let Some(before) = running(tx, zone_id, now).await? {
        let mut cancelled = before.clone();
        cancelled.cancelled_at = Some(now);
        tx.update(&before, &cancelled).await?;
    }
    Ok(())
}

#[derive(Debug, Clone)]
pub struct Boost {
    pub zone_id: i64,
    pub mode_code: String,
    pub temperature_c: Decimal,
    pub ends_at: DateTime,
}

/// Why nothing would come of adjusting the zone from outside.
async fn refuse_if_locked(tx: &mut Tx<'_>, zone: &Zone) -> Result<()> {
    let mode = tx
        .get::<OperatingMode>(zone.operating_mode_id)
        .await?
        .ok_or(Error::Internal("unknown operating mode"))?;
    let stage = tx
        .first(Query::<ZoneSensorFailureState>::new().eq("zone_id", zone.id))
        .await?
        .map(|state| state.stage);
    match remote::lock(&mode.code, stage.as_deref()) {
        Some(lock) => Err(Error::Conflict(lock.notice().to_owned())),
        None => Ok(()),
    }
}

/// Brings the next schedule point forward, as an override ending when it would fall.
pub async fn boost(tx: &mut Tx<'_>, actor: Actor<'_>, zone_id: i64) -> Result<Boost> {
    let zone = zones::visible(tx, actor.principal, zone_id).await?;
    authz::require(actor.principal, "override.create", Some(zone_id))?;
    let now = utcnow();
    refuse_if_locked(tx, &zone).await?;
    let timezone = setting(tx).await?.timezone;
    let schedule = points(tx, zone_id).await?;
    if schedule.is_empty() {
        return Err(Error::Conflict(remote::NO_SCHEDULE.to_owned()));
    }
    let zone_time = time_zone(&timezone)?;
    let unknown_next =
        || Error::Conflict("Die nächste Schaltung lässt sich nicht bestimmen.".to_owned());
    let ends_at = end_of_next_switch(tx, zone_id, now)
        .await?
        .ok_or_else(unknown_next)?;
    let rules = rules_points(&schedule)?;
    let upcoming = current_point(&rules, schedule_clock(instant(ends_at)?, &zone_time))
        .ok_or_else(unknown_next)?;
    let mode = tx.get::<SetpointMode>(upcoming.setpoint_mode_id).await?;
    let temperature = temperature_for(tx, zone_id, upcoming.setpoint_mode_id).await?;
    let (Some(mode), Some(temperature)) = (mode, temperature) else {
        return Err(Error::Conflict(remote::NO_TEMPERATURE.to_owned()));
    };
    write(tx, actor, zone_id, temperature, now, Some(ends_at))
        .await
        .map_err(|error| match error {
            Error::Invalid { .. } => Error::Internal("a stored setpoint is out of range"),
            other => other,
        })?;
    Ok(Boost {
        zone_id,
        mode_code: mode.code,
        temperature_c: temperature,
        ends_at,
    })
}

/// Running now or still to come.
async fn pending_vacation(tx: &mut Tx<'_>, now: DateTime) -> Result<Option<Vacation>> {
    let query = Query::<Vacation>::new()
        .is_null("cancelled_at")
        .gt("ends_at", now)
        .ascending("starts_at")
        .limit(1);
    Ok(tx.first(query).await?)
}

pub async fn vacation(tx: &mut Tx<'_>, principal: &Principal) -> Result<Option<Vacation>> {
    authz::require(principal, "zone.read", None)?;
    pending_vacation(tx, utcnow()).await
}

/// The first moment of a local day, as stored. Python's `datetime` starts in the year 1.
fn day_start(day: Date, timezone: &str) -> Result<DateTime> {
    let start = local_day_start(day, &time_zone(timezone)?)
        .map(naive_utc)
        .filter(|start| start.year() >= 1);
    start.ok_or(Error::Internal("moment out of range"))
}

/// Both days are local dates and included.
pub async fn create_vacation(
    tx: &mut Tx<'_>,
    actor: Actor<'_>,
    start_date: Date,
    end_date: Date,
    setback: Decimal,
) -> Result<Vacation> {
    authz::require(actor.principal, "vacation.manage", None)?;
    let timezone = setting(tx).await?.timezone;
    if end_date < start_date {
        return Err(Error::invalid(
            "end_date",
            "Das Ende darf nicht vor dem Beginn liegen.",
        ));
    }
    let setback = check_temperature(setback)?;
    if pending_vacation(tx, utcnow()).await?.is_some() {
        return Err(Error::invalid(
            "start_date",
            "Es gibt bereits einen laufenden oder geplanten Urlaub -- erst den bestehenden \
             beenden.",
        ));
    }
    let day_after = end_date
        .checked_add(1.day())
        .map_err(|_| Error::Internal("moment out of range"))?;
    let starts_at = day_start(start_date, &timezone)?;
    let ends_at = day_start(day_after, &timezone)?;
    let source = source_id(tx, actor.source).await?;
    let mut row = Vacation::new(starts_at, ends_at, setback, source);
    row.created_by_user_id = Some(actor.principal.user_id);
    row.created_by_token_id = actor.principal.token_id;
    row.id = tx.insert(&row).await?;
    let detail = format!("{start_date} – {end_date}, {setback} °C");
    vacation_audit(
        tx,
        actor,
        "create",
        row.id,
        "Urlaubsbetrieb angesetzt",
        Some(detail),
    )
    .await?;
    Ok(row)
}

async fn vacation_audit(
    tx: &mut Tx<'_>,
    actor: Actor<'_>,
    action: &str,
    id: i64,
    summary: &str,
    detail: Option<String>,
) -> Result<()> {
    audit::record(
        tx,
        Entry {
            source: actor.source,
            action,
            object_type: "vacation",
            object_id: Some(id.to_string()),
            summary: summary.to_owned(),
            user_id: Some(actor.principal.user_id),
            token_id: actor.principal.token_id,
            detail,
        },
    )
    .await?;
    Ok(())
}

/// Ends the pending or running vacation early; without one, nothing changes.
pub async fn cancel_vacation(tx: &mut Tx<'_>, actor: Actor<'_>) -> Result<()> {
    authz::require(actor.principal, "vacation.manage", None)?;
    let now = utcnow();
    if let Some(before) = pending_vacation(tx, now).await? {
        let mut cancelled = before.clone();
        cancelled.cancelled_at = Some(now);
        tx.update(&before, &cancelled).await?;
        vacation_audit(
            tx,
            actor,
            "update",
            before.id,
            "Urlaubsbetrieb vorzeitig beendet",
            None,
        )
        .await?;
    }
    Ok(())
}
