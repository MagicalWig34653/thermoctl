//! The weekly schedule of a zone (`domain/schedule.py`).

use thermoctl_auth::audit::{self, Entry};
use thermoctl_auth::authz;
use thermoctl_control::config;
use thermoctl_db::models::{SchedulePoint, SetpointMode, Zone};
use thermoctl_db::{Query, Tx};

use crate::zones;
use crate::{Actor, Error, Principal, Result};

const TAKEN: &str = "Zu diesem Zeitpunkt gibt es bereits einen Punkt.";

#[derive(Debug, Clone)]
pub struct Point {
    pub point: SchedulePoint,
    pub mode: SetpointMode,
}

pub(crate) async fn points(tx: &mut Tx<'_>, zone_id: i64) -> Result<Vec<SchedulePoint>> {
    let query = Query::<SchedulePoint>::new()
        .eq("zone_id", zone_id)
        .ascending("weekday")
        .ascending("minute_of_day");
    Ok(tx.select(query).await?)
}

/// The rows in the shape the control rules read.
pub(crate) fn rules_points(points: &[SchedulePoint]) -> Result<Vec<config::SchedulePoint>> {
    points
        .iter()
        .map(|row| {
            Ok(config::SchedulePoint {
                weekday: u8::try_from(row.weekday)
                    .map_err(|_| Error::Internal("weekday out of range"))?,
                minute_of_day: u16::try_from(row.minute_of_day)
                    .map_err(|_| Error::Internal("minute out of range"))?,
                setpoint_mode_id: row.setpoint_mode_id,
            })
        })
        .collect()
}

pub async fn list(tx: &mut Tx<'_>, principal: &Principal, zone_id: i64) -> Result<Vec<Point>> {
    zones::visible(tx, principal, zone_id).await?;
    let rows = points(tx, zone_id).await?;
    let mut listed = Vec::with_capacity(rows.len());
    for point in rows {
        if let Some(mode) = tx.get::<SetpointMode>(point.setpoint_mode_id).await? {
            listed.push(Point { point, mode });
        }
    }
    Ok(listed)
}

/// Audit entries of points name the zone too: a point's id alone says nothing once it is gone.
async fn record(
    tx: &mut Tx<'_>,
    actor: Actor<'_>,
    action: &str,
    zone: &Zone,
    point_id: i64,
    verb: &str,
    detail: Option<String>,
) -> Result<()> {
    audit::record(
        tx,
        Entry {
            source: actor.source,
            action,
            object_type: "schedule_point",
            object_id: Some(format!("{}:{point_id}", zone.id)),
            summary: format!("Zeitplanpunkt für Zone '{}' {verb}", zone.display_name),
            user_id: Some(actor.principal.user_id),
            token_id: actor.principal.token_id,
            detail,
        },
    )
    .await?;
    Ok(())
}

pub async fn create(
    tx: &mut Tx<'_>,
    actor: Actor<'_>,
    zone_id: i64,
    weekday: i64,
    minute: i64,
    mode_id: i64,
) -> Result<Point> {
    let zone = zones::visible(tx, actor.principal, zone_id).await?;
    authz::require(actor.principal, "schedule.manage", Some(zone_id))?;
    if !(1..=7).contains(&weekday) {
        return Err(Error::invalid(
            "weekday",
            "Bitte einen Wochentag auswählen.",
        ));
    }
    if !(0..=1439).contains(&minute) {
        return Err(Error::invalid(
            "time_of_day",
            "Bitte eine gültige Uhrzeit eingeben.",
        ));
    }
    let mode = tx
        .get::<SetpointMode>(mode_id)
        .await?
        .ok_or_else(|| Error::invalid("mode_id", "Dieser Modus ist nicht bekannt."))?;
    let taken = Query::<SchedulePoint>::new()
        .eq("zone_id", zone_id)
        .eq("weekday", weekday)
        .eq("minute_of_day", minute);
    if tx.first(taken).await?.is_some() {
        return Err(Error::invalid("time_of_day", TAKEN));
    }
    let mut point = SchedulePoint::new(zone_id, weekday, minute, mode_id);
    point.id = tx
        .insert(&point)
        .await
        .map_err(|error| Error::on_integrity(error, "time_of_day", TAKEN))?;
    record(tx, actor, "create", &zone, point.id, "angelegt", None).await?;
    Ok(Point { point, mode })
}

pub async fn delete(tx: &mut Tx<'_>, actor: Actor<'_>, zone_id: i64, point_id: i64) -> Result<()> {
    let zone = zones::visible(tx, actor.principal, zone_id).await?;
    authz::require(actor.principal, "schedule.manage", Some(zone_id))?;
    let point = tx
        .get::<SchedulePoint>(point_id)
        .await?
        .filter(|point| point.zone_id == zone_id)
        .ok_or_else(|| Error::NotFound("Zeitplanpunkt nicht gefunden".to_owned()))?;
    tx.delete(&point).await?;
    record(tx, actor, "delete", &zone, point_id, "gelöscht", None).await
}

/// Moves a point to another time; it keeps its id.
pub async fn move_point(
    tx: &mut Tx<'_>,
    actor: Actor<'_>,
    zone_id: i64,
    point_id: i64,
    weekday: i64,
    minute: i64,
) -> Result<Point> {
    let zone = zones::visible(tx, actor.principal, zone_id).await?;
    authz::require(actor.principal, "schedule.manage", Some(zone_id))?;
    let before = tx
        .get::<SchedulePoint>(point_id)
        .await?
        .filter(|point| point.zone_id == zone_id)
        .ok_or_else(|| Error::NotFound("Zeitplanpunkt nicht gefunden".to_owned()))?;
    let mode = tx
        .get::<SetpointMode>(before.setpoint_mode_id)
        .await?
        .ok_or(Error::Internal("a schedule point without a mode"))?;
    if before.weekday == weekday && before.minute_of_day == minute {
        return Ok(Point {
            point: before,
            mode,
        });
    }
    let taken = Query::<SchedulePoint>::new()
        .eq("zone_id", zone_id)
        .eq("weekday", weekday)
        .eq("minute_of_day", minute);
    if tx.first(taken).await?.is_some() {
        return Err(Error::invalid("time_of_day", TAKEN));
    }
    let detail = format!(
        "{} → {}",
        label(before.weekday, before.minute_of_day)?,
        label(weekday, minute)?
    );
    let mut point = before.clone();
    point.weekday = weekday;
    point.minute_of_day = minute;
    tx.update(&before, &point)
        .await
        .map_err(|error| Error::on_integrity(error, "time_of_day", TAKEN))?;
    record(
        tx,
        actor,
        "update",
        &zone,
        point_id,
        "verschoben",
        Some(detail),
    )
    .await?;
    Ok(Point { point, mode })
}

/// "Mo 06:00".
fn label(weekday: i64, minute: i64) -> Result<String> {
    const DAYS: [&str; 7] = ["Mo", "Di", "Mi", "Do", "Fr", "Sa", "So"];
    let day = usize::try_from(weekday - 1)
        .ok()
        .and_then(|index| DAYS.get(index))
        .ok_or(Error::Internal("weekday out of range"))?;
    Ok(format!("{day} {:02}:{:02}", minute / 60, minute % 60))
}
