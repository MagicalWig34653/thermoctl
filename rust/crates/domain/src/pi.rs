//! Manual changes of the PI integral (`domain/pi_intervention.py`, `pi_view.last_reset`).
//!
//! Nothing here acts on the control: a request is one new row of `pi_manual_request`, taken
//! over by the next control cycle.

use jiff::civil::DateTime;
use thermoctl_auth::audit::{self, Entry};
use thermoctl_auth::authz;
use thermoctl_auth::principal::UiProfile;
use thermoctl_db::models::{PiManualRequest, ShadowDecision, Zone, ZoneState};
use thermoctl_db::{Cond, Op, Query, Tx, utcnow};
use thermoctl_types::{Decimal, Rounding};

use crate::{Actor, Error, Principal, Result, zones};

const PLACES: u32 = 6;
const RESET: &str = "zurueckgesetzt";

#[derive(Debug, Clone)]
pub struct Pending {
    pub reason: String,
    pub integral: Decimal,
}

#[derive(Debug, Clone)]
pub struct LastReset {
    /// Naive UTC.
    pub at: DateTime,
    pub reason: Option<String>,
}

#[derive(Debug, Clone)]
pub struct State {
    pub zone_id: i64,
    pub enabled: bool,
    /// What the controller took over last.
    pub integral: Option<Decimal>,
    pub pending: Option<Pending>,
    pub last_reset: Option<LastReset>,
}

/// The integral is shown to the plant's side only, whatever rights an apartment account holds.
fn plant_view(principal: &Principal) -> Result<()> {
    if principal.ui_profile == UiProfile::Admin {
        return Ok(());
    }
    Err(Error::Forbidden(
        "Der I-Anteil ist nur in der Anlagensicht zugänglich".to_owned(),
    ))
}

/// The newest reset; an unbroken run of reset rows is one reset, told by its first row.
async fn last_reset(tx: &mut Tx<'_>, zone_id: i64) -> Result<Option<LastReset>> {
    let of_zone = || Query::<ShadowDecision>::new().eq("zone_id", zone_id);
    let resets = || of_zone().eq("pi_integrator_action", RESET);
    let Some(newest) = tx
        .first(resets().descending("decided_at").descending("id").limit(1))
        .await?
    else {
        return Ok(None);
    };
    let earlier = |at: DateTime, id: i64| {
        Cond::Any(vec![
            Cond::Compare("decided_at", Op::Lt, at.into()),
            Cond::All(vec![
                Cond::Compare("decided_at", Op::Eq, at.into()),
                Cond::Compare("id", Op::Lt, id.into()),
            ]),
        ])
    };
    let other = Cond::Any(vec![
        Cond::Compare("pi_integrator_action", Op::Eq, thermoctl_db::Value::Null),
        Cond::Compare("pi_integrator_action", Op::Ne, RESET.into()),
    ]);
    let boundary = tx
        .first(
            of_zone()
                .filter(earlier(newest.decided_at, newest.id))
                .filter(other)
                .descending("decided_at")
                .descending("id")
                .limit(1),
        )
        .await?;
    let mut run = resets();
    if let Some(boundary) = boundary {
        run = run.filter(Cond::Any(vec![
            Cond::Compare("decided_at", Op::Gt, boundary.decided_at.into()),
            Cond::All(vec![
                Cond::Compare("decided_at", Op::Eq, boundary.decided_at.into()),
                Cond::Compare("id", Op::Gt, boundary.id.into()),
            ]),
        ]));
    }
    let first = tx
        .first(run.ascending("decided_at").ascending("id").limit(1))
        .await?
        .ok_or(Error::Internal("a reset run without a row"))?;
    Ok(Some(LastReset {
        at: first.decided_at,
        reason: first.pi_reset_reason,
    }))
}

async fn latest_request(tx: &mut Tx<'_>, zone_id: i64) -> Result<Option<PiManualRequest>> {
    let query = Query::<PiManualRequest>::new()
        .eq("zone_id", zone_id)
        .descending("id")
        .limit(1);
    Ok(tx.first(query).await?)
}

async fn zone_state(tx: &mut Tx<'_>, zone_id: i64) -> Result<Option<ZoneState>> {
    Ok(tx
        .first(Query::<ZoneState>::new().eq("zone_id", zone_id))
        .await?)
}

async fn view(tx: &mut Tx<'_>, zone: &Zone) -> Result<State> {
    let state = zone_state(tx, zone.id).await?;
    let pending = latest_request(tx, zone.id).await?;
    Ok(State {
        zone_id: zone.id,
        enabled: zone.pi_enabled,
        integral: state.map(|state| state.pi_integral),
        pending: pending.map(|request| Pending {
            reason: request.reason,
            integral: request.integral,
        }),
        last_reset: last_reset(tx, zone.id).await?,
    })
}

/// Needs `zone.read` and the plant view.
pub async fn read(tx: &mut Tx<'_>, principal: &Principal, zone_id: i64) -> Result<State> {
    let zone = zones::visible(tx, principal, zone_id).await?;
    authz::require(principal, "zone.read", Some(zone_id))?;
    plant_view(principal)?;
    view(tx, &zone).await
}

async fn managed(tx: &mut Tx<'_>, principal: &Principal, zone_id: i64) -> Result<Zone> {
    let zone = zones::visible(tx, principal, zone_id).await?;
    authz::require(principal, "zone.manage", Some(zone_id))?;
    plant_view(principal)?;
    Ok(zone)
}

async fn request(
    tx: &mut Tx<'_>,
    actor: Actor<'_>,
    zone: &Zone,
    reason: &str,
    value: Decimal,
    action: &str,
    summary: String,
) -> Result<State> {
    let not_active = || {
        Error::Conflict(
            "Für diesen Raum läuft keine PI-Regelung mit gespeichertem Zustand.".to_owned(),
        )
    };
    if !zone.pi_enabled {
        return Err(not_active());
    }
    let state = zone_state(tx, zone.id).await?.ok_or_else(not_active)?;
    let mut row = PiManualRequest::new(zone.id, reason.to_owned(), value, utcnow());
    row.id = tx.insert(&row).await?;
    let mut detail = format!(
        "bisher {}, neu {}; wirkt im nächsten Regelzyklus",
        state.pi_integral,
        value.to_fixed(PLACES)
    );
    let replaced = tx
        .first(
            Query::<PiManualRequest>::new()
                .eq("zone_id", zone.id)
                .lt("id", row.id)
                .descending("id")
                .limit(1),
        )
        .await?;
    if let Some(replaced) = replaced {
        detail.push_str(&format!(
            "; ersetzt die vorgemerkte Anforderung {}",
            replaced.reason
        ));
    }
    audit::record(
        tx,
        Entry {
            source: actor.source,
            action,
            object_type: "zone",
            object_id: Some(zone.id.to_string()),
            summary,
            user_id: Some(actor.principal.user_id),
            token_id: actor.principal.token_id,
            detail: Some(detail),
        },
    )
    .await?;
    let mut state = view(tx, zone).await?;
    if let Some(pending) = &mut state.pending {
        pending.integral = value;
    }
    Ok(state)
}

/// The next control cycle starts from zero.
pub async fn reset(tx: &mut Tx<'_>, actor: Actor<'_>, zone_id: i64) -> Result<State> {
    let zone = managed(tx, actor.principal, zone_id).await?;
    let summary = format!(
        "I-Anteil von {} zurücksetzen angefordert",
        zone.display_name
    );
    request(
        tx,
        actor,
        &zone,
        "manuell_reset",
        Decimal::new(0, -6),
        "pi.integral_reset",
        summary,
    )
    .await
}

/// What a caller asked for, as far as the adapter could read it.
#[derive(Debug, Clone, Copy)]
pub enum Wanted {
    Number(Decimal),
    Infinite,
    Unreadable,
}

/// The next control cycle goes on from this value between 0 and 1.
pub async fn set(tx: &mut Tx<'_>, actor: Actor<'_>, zone_id: i64, wanted: Wanted) -> Result<State> {
    let zone = managed(tx, actor.principal, zone_id).await?;
    let outside = || Error::invalid("value", "Der I-Anteil muss zwischen 0 und 1 liegen.");
    let value = match wanted {
        Wanted::Number(value) => value,
        Wanted::Infinite => return Err(outside()),
        Wanted::Unreadable => {
            return Err(Error::invalid(
                "value",
                "Bitte eine Zahl von 0 bis 1 angeben.",
            ));
        }
    };
    if value < Decimal::ZERO || value > Decimal::from(1) {
        return Err(outside());
    }
    let mut value = value
        .quantize(PLACES, Rounding::HalfEven)
        .ok_or_else(outside)?;
    if value == Decimal::ZERO {
        value = Decimal::new(0, -6);
    }
    let summary = format!(
        "I-Anteil von {} auf {} setzen angefordert",
        zone.display_name,
        value.to_fixed(PLACES)
    );
    request(
        tx,
        actor,
        &zone,
        "manuell_gesetzt",
        value,
        "pi.integral_set",
        summary,
    )
    .await
}

/// A reason text of the control as this caller may read it: without the plant view the duty
/// cycle is cut out, because the integral can be worked out from it.
pub fn reason_for(principal: &Principal, reason: &str) -> String {
    if principal.ui_profile == UiProfile::Admin {
        return reason.to_owned();
    }
    const LEAD: &str = "PI-Regelung: ";
    let mut out = String::new();
    let mut rest = reason;
    while let Some(at) = rest.find(LEAD) {
        let from = &rest[at..];
        match duty(from) {
            Some((keep, end)) => {
                out.push_str(&rest[..at]);
                out.push_str(&from[..keep]);
                rest = &from[end..];
            }
            None => {
                out.push_str(&rest[..at + LEAD.len()]);
                rest = &rest[at + LEAD.len()..];
            }
        }
    }
    out.push_str(rest);
    out
}

/// In a text that starts with the PI lead: how much to keep and where the duty cycle ends.
/// Older and truncated rows of the log are covered too.
fn duty(text: &str) -> Option<(usize, usize)> {
    let rest = text.strip_prefix("PI-Regelung: ")?;
    let rest = rest
        .strip_prefix("Abweichung ")
        .or_else(|| rest.strip_prefix("Fehler "))?;
    let number = rest.trim_start_matches(|c: char| c.is_ascii_digit() || "-+.,Ee".contains(c));
    if number.len() == rest.len() {
        return None;
    }
    let rest = number
        .strip_prefix(' ')
        .unwrap_or(number)
        .strip_prefix('K')?;
    let keep = text.len() - rest.len();
    let rest = rest.strip_prefix(", T")?;
    let after = if let Some(value) = rest.strip_prefix("astgrad") {
        value.strip_prefix(' ').map_or(value, |value| {
            let value = after_number(value);
            value
                .strip_prefix(" %")
                .or_else(|| value.strip_prefix('%'))
                .unwrap_or(value)
        })
    } else {
        // Cut off by the width of the column, only at the end of the text.
        let tail = rest.strip_suffix('\n').unwrap_or(rest);
        if !"astgra".starts_with(tail) {
            return None;
        }
        &rest[tail.len()..]
    };
    Some((keep, text.len() - after.len()))
}

fn after_number(text: &str) -> &str {
    let unsigned = text.strip_prefix(['-', '+']).unwrap_or(text);
    let digits = |text: &str| text.trim_start_matches(|c: char| c.is_ascii_digit()).len();
    let mut rest = &unsigned[unsigned.len() - digits(unsigned)..];
    if rest.len() == unsigned.len() {
        return text;
    }
    if let Some(fraction) = rest.strip_prefix(['.', ',']) {
        rest = &fraction[fraction.len() - digits(fraction)..];
    }
    if let Some(exponent) = rest.strip_prefix('E') {
        let exponent = exponent.strip_prefix(['-', '+']).unwrap_or(exponent);
        rest = &exponent[exponent.len() - digits(exponent)..];
    }
    rest
}
