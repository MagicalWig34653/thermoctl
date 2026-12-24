//! The reasoned decisions of the shadow run.

use thermoctl_db::models::ShadowDecision;
use thermoctl_db::{Query, Tx};

use crate::{Principal, Result, zones};

/// Newest first, at most `count`. Needs the zone to be visible.
pub async fn latest(
    tx: &mut Tx<'_>,
    principal: &Principal,
    zone_id: i64,
    count: i64,
) -> Result<Vec<ShadowDecision>> {
    zones::visible(tx, principal, zone_id).await?;
    let query = Query::<ShadowDecision>::new()
        .eq("zone_id", zone_id)
        .descending("decided_at")
        .descending("id")
        .limit(count.unsigned_abs().try_into().unwrap_or(u32::MAX));
    Ok(tx.select(query).await?)
}
