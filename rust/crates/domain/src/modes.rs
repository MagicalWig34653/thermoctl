//! Setpoint modes and the setpoints of a zone (`domain/modes.py`).

use std::collections::BTreeMap;

use thermoctl_auth::audit::{self, Entry};
use thermoctl_auth::authz;
use thermoctl_db::models::{SetpointMode, ZoneSetpoint};
use thermoctl_db::{Query, Tx, rules};
use thermoctl_types::{Decimal, Rounding};

use crate::zones;
use crate::{Actor, Error, Principal, Result};

pub const MINIMUM_TEMPERATURE_C: Decimal = Decimal::new(-200, -1);
pub const MAXIMUM_TEMPERATURE_C: Decimal = Decimal::new(350, -1);

/// The one bound of every setpoint. Returns the value with one decimal place.
pub fn check_temperature(temperature: Decimal) -> Result<Decimal> {
    if temperature < MINIMUM_TEMPERATURE_C || temperature > MAXIMUM_TEMPERATURE_C {
        return Err(Error::invalid(
            "temperatur",
            "Die Temperatur muss zwischen -20,0 und 35,0 °C liegen.",
        ));
    }
    let too_fine = || {
        Error::invalid(
            "temperatur",
            "Die Temperatur darf höchstens eine Nachkommastelle haben.",
        )
    };
    let rounded = temperature
        .quantize(1, Rounding::HalfEven)
        .ok_or_else(too_fine)?;
    // Python refuses by the exponent, so `21.10` is refused too.
    if decimal_places(temperature) > 1 {
        return Err(too_fine());
    }
    Ok(rounded)
}

/// `-as_tuple().exponent`, never below zero.
pub(crate) fn decimal_places(value: Decimal) -> usize {
    let text = value.to_string();
    match text.split_once('E') {
        Some((digits, exponent)) => {
            let places = digits.split_once('.').map_or(0, |(_, rest)| rest.len());
            let exponent: i64 = exponent.parse().unwrap_or(0);
            usize::try_from((places as i64).saturating_sub(exponent)).unwrap_or(0)
        }
        None => text.split_once('.').map_or(0, |(_, rest)| rest.len()),
    }
}

/// Whoever may see any zone may see the modes.
async fn mode_access(tx: &mut Tx<'_>, principal: &Principal) -> Result<()> {
    if zones::list(tx, principal).await?.is_empty() {
        authz::require(principal, "zone.read", None)?;
    }
    Ok(())
}

pub(crate) async fn all(tx: &mut Tx<'_>) -> Result<Vec<SetpointMode>> {
    let query = Query::<SetpointMode>::new()
        .ascending("sort_order")
        .ascending("code");
    Ok(tx.select(query).await?)
}

pub async fn list(tx: &mut Tx<'_>, principal: &Principal) -> Result<Vec<SetpointMode>> {
    mode_access(tx, principal).await?;
    all(tx).await
}

pub async fn create(
    tx: &mut Tx<'_>,
    actor: Actor<'_>,
    code: &str,
    name: &str,
    sort_order: i64,
) -> Result<SetpointMode> {
    authz::require(actor.principal, "mode.manage", None)?;
    let code = strip(code);
    let name = strip(name);
    let notice = if code.is_empty() {
        Some(("code", "Der technische Code darf nicht leer sein."))
    } else if code.chars().count() > 32 {
        Some((
            "code",
            "Der technische Code darf höchstens 32 Zeichen haben.",
        ))
    } else if name.is_empty() {
        Some(("name", "Der Name darf nicht leer sein."))
    } else if name.chars().count() > 64 {
        Some(("name", "Der Name darf höchstens 64 Zeichen haben."))
    } else {
        None
    };
    if let Some((field, notice)) = notice {
        return Err(Error::invalid(field, notice));
    }
    let taken = Query::<SetpointMode>::new().eq("code", code);
    if tx.first(taken).await?.is_some() {
        return Err(Error::invalid(
            "code",
            "Dieser technische Code ist bereits vergeben.",
        ));
    }
    let mut mode = SetpointMode::new(code.to_owned(), name.to_owned());
    mode.sort_order = sort_order;
    mode.id = tx.insert(&mode).await?;
    audit::record(
        tx,
        Entry {
            source: "web",
            action: "create",
            object_type: "setpoint_mode",
            object_id: Some(mode.id.to_string()),
            summary: format!("Sollwert-Modus '{}' angelegt", mode.name),
            user_id: Some(actor.principal.user_id),
            ..Entry::default()
        },
    )
    .await?;
    Ok(mode)
}

/// Python's `str.strip`, which also takes the separators U+001C to U+001F.
pub(crate) fn strip(text: &str) -> &str {
    text.trim_matches(|c: char| c.is_whitespace() || ('\u{1c}'..='\u{1f}').contains(&c))
}

#[derive(Debug, Clone)]
pub struct Setpoint {
    pub mode: SetpointMode,
    pub temperature_c: Option<Decimal>,
}

async fn stored(tx: &mut Tx<'_>, zone_id: i64) -> Result<BTreeMap<i64, Decimal>> {
    let rows = tx
        .select(Query::<ZoneSetpoint>::new().eq("zone_id", zone_id))
        .await?;
    Ok(rows
        .into_iter()
        .map(|row| (row.setpoint_mode_id, row.temperature_c))
        .collect())
}

async fn listed(tx: &mut Tx<'_>, zone_id: i64) -> Result<Vec<Setpoint>> {
    let values = stored(tx, zone_id).await?;
    Ok(all(tx)
        .await?
        .into_iter()
        .map(|mode| Setpoint {
            temperature_c: values.get(&mode.id).copied(),
            mode,
        })
        .collect())
}

pub async fn setpoints(
    tx: &mut Tx<'_>,
    principal: &Principal,
    zone_id: i64,
) -> Result<Vec<Setpoint>> {
    zones::visible(tx, principal, zone_id).await?;
    listed(tx, zone_id).await
}

/// Writes the given values of a zone; `None` removes a mode's value. In the order given, a later
/// entry of the same mode replaces an earlier one.
pub async fn update_setpoints(
    tx: &mut Tx<'_>,
    actor: Actor<'_>,
    zone_id: i64,
    entries: &[(i64, Option<Decimal>)],
) -> Result<Vec<Setpoint>> {
    let zone = zones::visible(tx, actor.principal, zone_id).await?;
    authz::require(actor.principal, "setpoint.write", Some(zone_id))?;
    let mut values: Vec<(i64, Option<Decimal>)> = Vec::new();
    for &(mode_id, temperature) in entries {
        match values.iter_mut().find(|(known, _)| *known == mode_id) {
            Some(entry) => entry.1 = temperature,
            None => values.push((mode_id, temperature)),
        }
    }
    // Every value is checked before any row is touched.
    for (_, temperature) in &mut values {
        if let Some(value) = temperature {
            *value = check_temperature(*value).map_err(|error| match error {
                Error::Invalid { notice, .. } => Error::invalid("temperature_c", notice),
                other => other,
            })?;
        }
    }
    let existing = stored(tx, zone_id).await?;
    let mut changed = false;
    for (mode_id, temperature) in values {
        let old = existing.get(&mode_id).copied();
        match temperature {
            None => {
                if old.is_some() {
                    let query = Query::<ZoneSetpoint>::new()
                        .eq("zone_id", zone_id)
                        .eq("setpoint_mode_id", mode_id);
                    tx.delete_where(query).await?;
                    changed = true;
                }
            }
            Some(value) if old == Some(value) => {}
            Some(value) => {
                rules::write_setpoint(tx, zone_id, mode_id, value)
                    .await
                    .map_err(|error| match error {
                        thermoctl_db::Error::ForeignKeyViolation(_)
                        | thermoctl_db::Error::UniqueViolation(_) => Error::invalid(
                            "temperature_c",
                            "Der Modus oder Raum existiert nicht mehr.",
                        ),
                        other => Error::Db(other),
                    })?;
                changed = true;
            }
        }
    }
    if changed {
        audit::record(
            tx,
            Entry {
                source: "web",
                action: "update",
                object_type: "zone_setpoint",
                object_id: Some(zone.id.to_string()),
                summary: format!("Sollwerte für Zone '{}' geändert", zone.display_name),
                user_id: Some(actor.principal.user_id),
                ..Entry::default()
            },
        )
        .await?;
    }
    listed(tx, zone_id).await
}

/// The stored temperature of one mode in one zone.
pub(crate) async fn temperature_for(
    tx: &mut Tx<'_>,
    zone_id: i64,
    mode_id: i64,
) -> Result<Option<Decimal>> {
    let query = Query::<ZoneSetpoint>::new()
        .eq("zone_id", zone_id)
        .eq("setpoint_mode_id", mode_id);
    Ok(tx.first(query).await?.map(|row| row.temperature_c))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn check(text: &str) -> std::result::Result<String, String> {
        check_temperature(text.parse().unwrap())
            .map(|value| value.to_string())
            .map_err(|error| error.to_string())
    }

    #[test]
    fn a_temperature_is_bounded_and_has_at_most_one_place() {
        assert_eq!(check("21"), Ok("21.0".to_owned()));
        assert_eq!(check("-20"), Ok("-20.0".to_owned()));
        assert_eq!(check("35.0"), Ok("35.0".to_owned()));
        assert!(check("35.1").unwrap_err().contains("zwischen"));
        assert!(check("-20.1").unwrap_err().contains("zwischen"));
        assert!(check("21.10").unwrap_err().contains("Nachkommastelle"));
        assert!(check("1E-7").unwrap_err().contains("Nachkommastelle"));
        assert_eq!(check("2E+1"), Ok("20.0".to_owned()));
    }
}
