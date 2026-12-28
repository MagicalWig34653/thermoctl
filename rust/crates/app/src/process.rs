//! The running service (`app.py` start-up and `services/shadow_loop.py`), without web, REST and
//! MCP.
//!
//! Nothing that moves something is sent unless all of these hold: control was armed when the
//! process started (`armed_at_startup`, frozen), it is armed now (asked before every command),
//! and this instance holds the lead (asked before every command). Every failed read counts as
//! "no".

use std::cell::{Cell, RefCell};
use std::collections::BTreeSet;
use std::path::Path;
use std::rc::Rc;
use std::sync::{Arc, PoisonError};
use std::time::Duration;

use jiff::{SignedDuration, Timestamp};
use serde_json::json;
use thermoctl_db::models::{Device, Integration, SensorFailureEpisode, Setting};
use thermoctl_db::{Db, Query, Tx, rules};
use thermoctl_devices::commands::subscriptions as command_subscriptions;
use thermoctl_devices::forecast::{ForecastCache, OPEN_METEO_URL};
use thermoctl_devices::meross::HttpJsonTransport;
use thermoctl_devices::meross::session::{Account, SessionCache, StoredAccount};
use thermoctl_devices::mqtt::{self, ClientConfig, Event, Message, MqttClient, Route, Timing, Tls};
use thermoctl_devices::publish::store::{Notice as HaNotice, Store};
use thermoctl_devices::publish::{self, PublicationState};
use thermoctl_devices::secret::Secret;
use tokio::signal::unix::{SignalKind, signal};
use tokio::sync::{mpsc, watch};
use tokio::task::{JoinSet, LocalSet};

use crate::commands;
use crate::config::Config;
use crate::cycle;
use crate::error::{AppError, Result};
use crate::health::{Health, Slot, current};
use crate::ingest::{Ingest, Source};
use crate::links::Links;
use crate::log::{self, Level};
use crate::notices::{self, Notice};
use crate::retention;
use crate::store::DbStore;
use crate::{meross, webhook};

const LOGGER: &str = "thermoctl.app";
const LOOP: &str = "thermoctl.services.shadow_loop";
const DEFAULT_INTERVAL: i64 = 60;
const DEFAULT_TAKEOVER_CYCLES: i64 = 5;
const DAY: SignedDuration = SignedDuration::from_hours(24);
const MEROSS_REFRESH: SignedDuration = SignedDuration::from_hours(1);
/// What a container runtime grants is ten seconds; the running cycle gets most of it.
const SHUTDOWN_GRACE: Duration = Duration::from_secs(8);
const LONGEST_RESTART_DELAY: Duration = Duration::from_secs(60);

fn info(logger: &str, message: &str) {
    log::write(Level::Info, logger, message, &[]);
}

fn failed(logger: &str, message: &str, error: &dyn std::fmt::Display) {
    log::write(
        Level::Error,
        logger,
        message,
        &[("error", json!(error.to_string()))],
    );
}

/// Sets how the core rounds. Must happen before the first cycle.
pub fn apply_column_rounding(db: &Db) {
    thermoctl_control::storage::use_exact_columns(!db.is_sqlite());
}

/// `armed_at_startup` is the publisher's half of the first bolt (Meross sockets).
fn publish_config(config: &Config, armed_at_startup: bool) -> publish::Config {
    let external = config.external.as_ref();
    publish::Config {
        prefix: config.mqtt_prefix.clone(),
        zigbee_base: external
            .map_or(&config.mqtt_base_topic, |e| &e.base_topic)
            .clone(),
        external_device_prefix: external.map(|e| e.device_prefix()),
        armed_at_startup,
    }
}

struct Context {
    db: Db,
    config: Config,
    holder: String,
    /// The first bolt: `control_armed` as it stood when the process started.
    armed_at_startup: bool,
    primary: Slot,
    external: Slot,
    published: tokio::sync::Mutex<PublicationState>,
    health: Option<Arc<Health>>,
    in_flight: RefCell<BTreeSet<i64>>,
    bridge_reachable: Cell<Option<bool>>,
    meross: tokio::sync::Mutex<SessionCache>,
}

impl Context {
    fn publish_config(&self) -> publish::Config {
        publish_config(&self.config, self.armed_at_startup)
    }

    fn links(&self) -> Links {
        Links {
            primary: current(&self.primary),
            external: current(&self.external),
            ..Links::default()
        }
    }

    fn cycle_failed(&self) {
        if let Some(health) = &self.health {
            health.cycle_failed();
        }
    }
}

async fn setting(tx: &mut Tx<'_>) -> Result<Option<Setting>> {
    Ok(tx.get::<Setting>(1).await?)
}

async fn interval_of(db: &Db) -> Result<i64> {
    let mut tx = db.begin().await?;
    let row = setting(&mut tx).await?;
    tx.rollback().await?;
    Ok(row.map_or(DEFAULT_INTERVAL, |row| row.shadow_interval_seconds))
}

async fn claim(db: &Db, holder: &str) -> Result<bool> {
    let mut tx = db.begin_for_writing().await?;
    let row = setting(&mut tx).await?;
    let (interval, cycles) = row.map_or((DEFAULT_INTERVAL, DEFAULT_TAKEOVER_CYCLES), |row| {
        (row.shadow_interval_seconds, row.cluster_takeover_cycles)
    });
    let leads = rules::try_become_leader(&mut tx, holder, interval.saturating_mul(cycles)).await?;
    tx.commit().await?;
    Ok(leads)
}

async fn release(db: &Db, holder: &str) -> Result<()> {
    let mut tx = db.begin_for_writing().await?;
    rules::release_leadership(&mut tx, holder).await?;
    tx.commit().await?;
    Ok(())
}

async fn forecast_location(
    db: &Db,
) -> Result<Option<(thermoctl_db::Decimal, thermoctl_db::Decimal)>> {
    let mut tx = db.begin().await?;
    let row = setting(&mut tx).await?;
    tx.rollback().await?;
    Ok(row
        .filter(|row| row.solar_forecast_enabled)
        .and_then(|row| Some((row.solar_forecast_latitude?, row.solar_forecast_longitude?))))
}

/// Python's `_shadow_loop_needed`: an instance with nothing to control must not take the lead.
fn loop_needed(config: &Config, account: &Account) -> bool {
    config.gateway_health_port.is_some()
        || config.mqtt_enabled
        || config.external.is_some()
        || (account.email.is_some() && account.password.is_some())
}

async fn setting_row(db: &Db) -> Result<Option<Setting>> {
    let mut tx = db.begin().await?;
    let row = setting(&mut tx).await?;
    tx.rollback().await?;
    Ok(row)
}

/// The environment's account, overridden by what the interface saved.
fn account_of(row: Option<Setting>, config: &Config) -> Account {
    let account = Account {
        api_base: config.meross_api_base.clone(),
        email: config.meross_email.clone(),
        password: config.meross_password.clone(),
    };
    match row {
        Some(row) => account.with_stored(&StoredAccount {
            api_base: row.meross_api_base,
            email: row.meross_email,
            password: row.meross_password.map(IntoSecret::into_secret),
        }),
        None => account,
    }
}

async fn meross_account(db: &Db, config: &Config) -> Result<Account> {
    Ok(account_of(setting_row(db).await?, config))
}

trait IntoSecret {
    fn into_secret(self) -> Secret;
}

impl IntoSecret for String {
    fn into_secret(self) -> Secret {
        Secret::new(self)
    }
}

async fn refresh_meross(context: Rc<Context>, now: Timestamp) {
    let run = async {
        let account = meross_account(&context.db, &context.config).await?;
        let found = context
            .meross
            .lock()
            .await
            .fetch_devices(&account, &HttpJsonTransport, now)
            .await;
        let Some(found) = found else {
            return Ok(());
        };
        let mut tx = context.db.begin_for_writing().await?;
        let new = meross::save_devices(&mut tx, &found, now).await?;
        tx.commit().await?;
        log::write(
            Level::Info,
            "thermoctl.services.meross_discovery",
            "Meross devices reconciled",
            &[("found", json!(found.len())), ("new", json!(new))],
        );
        Ok::<_, AppError>(())
    };
    if let Err(error) = run.await {
        failed(LOGGER, "Meross reconciliation failed", &error);
    }
}

fn ha_notice(notice: &Notice) -> HaNotice {
    HaNotice {
        key: notice.key.clone(),
        severity: notice.severity,
        title: notice.title.clone(),
        text: notice.text.clone(),
        kind: notice.kind,
    }
}

async fn finish_episode(db: &Db, id: i64, final_state: &str) -> Result<()> {
    let mut tx = db.begin_for_writing().await?;
    if let Some(before) = tx.get::<SensorFailureEpisode>(id).await? {
        let pending = match before.notification_state.as_str() {
            "melden_laeuft" => final_state == "gemeldet",
            "entwarnung_laeuft" => final_state != "gemeldet",
            _ => false,
        };
        if pending {
            let mut after = before.clone();
            after.notification_state = final_state.to_owned();
            tx.update(&before, &after).await?;
        }
    }
    tx.commit().await?;
    Ok(())
}

/// An episode whose notice is on its way. Freed on drop: a panic while sending must not keep
/// the episode from being retried until the restart.
struct Sending<'a> {
    in_flight: &'a RefCell<BTreeSet<i64>>,
    episode: i64,
}

impl Drop for Sending<'_> {
    fn drop(&mut self) {
        self.in_flight.borrow_mut().remove(&self.episode);
    }
}

async fn deliver_emergency(context: Rc<Context>, dispatch: notices::Dispatch, send: bool) {
    let _sending = Sending {
        in_flight: &context.in_flight,
        episode: dispatch.episode_id,
    };
    let key = [("key", json!(dispatch.notice.key))];
    let delivered = if send {
        webhook::deliver(&context.db, &context.config, &dispatch.notice.devices())
            .await
            .unwrap_or_else(|error| {
                failed(LOOP, "cannot send the emergency operation notice", &error);
                false
            })
    } else {
        true
    };
    if !delivered && !dispatch.is_retry {
        log::write(
            Level::Warning,
            LOOP,
            "emergency operation notice not delivered -- one more attempt follows",
            &key,
        );
    } else {
        if !delivered {
            log::write(
                Level::Error,
                LOOP,
                "emergency operation notice not delivered on the second attempt either -- no \
                 further one follows",
                &key,
            );
        }
        if let Err(error) =
            finish_episode(&context.db, dispatch.episode_id, dispatch.final_state).await
        {
            failed(
                LOOP,
                "cannot advance the emergency operation episode after sending -- the next cycle \
                 repeats the notice once",
                &error,
            );
        }
    }
}

struct Schedule {
    retention: Timestamp,
    meross: Timestamp,
    forecast: ForecastCache,
    /// The Meross account of the last pass: a changed one is reconciled at once.
    account: Option<(String, Option<String>, Option<Secret>)>,
}

const DEFAULT_PAUSE: Duration = Duration::from_secs(60);

fn pause_after(read: &Result<i64>, before: Duration) -> Duration {
    match read {
        Ok(seconds) => Duration::from_secs(u64::try_from(*seconds).unwrap_or(1).max(1)),
        Err(_) => before,
    }
}

/// Whether the switches of the plant and the zone let this notice through (`_notice_enabled`).
async fn enabled(lookup: Option<&mut Tx<'_>>, notice: &Notice, setting: Option<&Setting>) -> bool {
    let Some(tx) = lookup else {
        return true;
    };
    notices::deliverable(tx, notice, setting)
        .await
        .unwrap_or_else(|error| {
            log::write(
                Level::Error,
                LOOP,
                "cannot read the notice switches of the zone -- the notice is delivered",
                &[
                    ("key", json!(notice.key)),
                    ("error", json!(error.to_string())),
                ],
            );
            true
        })
}

type Flagged<T> = Vec<(T, bool)>;

/// Which notices are to be sent. It cannot fail: the cycle is committed and the state has moved
/// on, so a notice dropped here would never be raised again.
async fn delivery_flags(
    lookup: thermoctl_db::Result<Tx<'_>>,
    setting: Option<&Setting>,
    notices: Vec<Notice>,
    emergencies: Vec<notices::Dispatch>,
) -> (Flagged<Notice>, Flagged<notices::Dispatch>) {
    let mut lookup = lookup
        .inspect_err(|error| {
            failed(
                LOOP,
                "cannot read the notice switches -- every notice is delivered",
                error,
            );
        })
        .ok();
    let mut flagged = Vec::new();
    for notice in notices {
        let send = enabled(lookup.as_mut(), &notice, setting).await;
        flagged.push((notice, send));
    }
    let mut dispatches = Vec::new();
    for dispatch in emergencies {
        let send = enabled(lookup.as_mut(), &dispatch.notice, setting).await;
        dispatches.push((dispatch, send));
    }
    if let Some(tx) = lookup
        && let Err(error) = tx.rollback().await
    {
        failed(LOOP, "cannot end the read of the notice switches", &error);
    }
    (flagged, dispatches)
}

/// The daily clean-up, in a transaction of its own and only when it is due. A failure is logged
/// and retried with the next cycle; it must not stop the notices of the committed cycle.
async fn clean_up_if_due(
    due: &mut Timestamp,
    now: Timestamp,
    clean_up: impl AsyncFnOnce() -> Result<()>,
) -> bool {
    if now < *due {
        return true;
    }
    match clean_up().await {
        Ok(()) => {
            *due = now.checked_add(DAY).unwrap_or(now);
            true
        }
        Err(error) => {
            failed(LOOP, "clean-up failed -- another attempt follows", &error);
            false
        }
    }
}

/// One cycle of the leading instance.
async fn one_cycle(context: &Rc<Context>, schedule: &mut Schedule, now: Timestamp) -> Result<bool> {
    let db = &context.db;
    let forecast = match forecast_location(db).await? {
        Some((latitude, longitude)) => schedule.forecast.get(latitude, longitude, now).await,
        None => None,
    };
    let mut links = context.links();
    let account = meross_account(&context.db, &context.config).await?;
    let used = (
        account.api_base.clone(),
        account.email.clone(),
        account.password.clone(),
    );
    if schedule.account.as_ref().is_some_and(|last| *last != used) {
        schedule.meross = now;
    }
    schedule.account = Some(used);
    // Signed in before the transaction opens: it must not wait for somebody else's cloud.
    if links.primary.is_some() {
        let mut cache = context.meross.lock().await;
        match cache.ensure(&account, &HttpJsonTransport, now).await {
            Ok(connection) => links.meross = connection.cloned(),
            Err(error) => links.meross_rejection = Some(error.to_string()),
        }
    }
    let base = context.publish_config().zigbee_base;
    // Taken before the write lock: a message handler holds it while waiting for the database.
    let mut published = context.published.lock().await;
    let mut tx = db.begin_for_writing().await?;
    let in_flight = context.in_flight.borrow().clone();
    let sending = |id| in_flight.contains(&id);
    let controlled = cycle::control(&mut tx, &base, now, forecast, &sending).await?;
    let Some(controlled) = controlled else {
        tx.rollback().await?;
        return Ok(true);
    };
    let zones_failed = !controlled.failed_zones.is_empty();
    let mut command_notices = Vec::new();
    if links.primary.is_some() || links.external.is_some() {
        let mut store = DbStore::resume(db, tx, &base, &context.holder);
        let report = publish::cycle(
            &mut store,
            &mut links,
            &mut published,
            &context.publish_config(),
            now,
            "system",
        )
        .await
        .map_err(|error| AppError::data(error.to_string()))?;
        store.commit().await?;
        for (device, property, reason) in report.blocked_channels {
            log::write(
                Level::Warning,
                "thermoctl.services.publishing",
                "unsafe write channel is not sent",
                &[
                    ("device", json!(device)),
                    ("property", json!(property)),
                    ("reason", json!(reason)),
                ],
            );
        }
        command_notices = report.notices;
    } else {
        tx.commit().await?;
    }
    let cleaned_up = clean_up_if_due(&mut schedule.retention, now, async || {
        let mut tx = db.begin_for_writing().await?;
        retention::run(&mut tx, now).await?;
        tx.commit().await?;
        Ok(())
    })
    .await;
    drop(published);
    if links.meross_invalidated {
        context.meross.lock().await.invalidate();
    }
    if now >= schedule.meross {
        schedule.meross = now.checked_add(MEROSS_REFRESH).unwrap_or(now);
        tokio::task::spawn_local(refresh_meross(context.clone(), now));
    }

    let mut outgoing: Vec<Notice> = controlled.notices;
    outgoing.extend(command_notices.into_iter().map(|notice| Notice {
        key: notice.key,
        severity: notice.severity,
        title: notice.title,
        text: notice.text,
        kind: notice.kind,
    }));
    let (flagged, emergencies) = delivery_flags(
        db.begin().await,
        Some(&controlled.configuration.setting),
        outgoing,
        controlled.emergencies,
    )
    .await;
    for (dispatch, send) in emergencies {
        context.in_flight.borrow_mut().insert(dispatch.episode_id);
        tokio::task::spawn_local(deliver_emergency(context.clone(), dispatch, send));
    }
    for (notice, send) in flagged {
        if send {
            let context = context.clone();
            let devices = notice.devices();
            tokio::task::spawn_local(async move {
                if let Err(error) = webhook::deliver(&context.db, &context.config, &devices).await {
                    failed(LOOP, "fault notice not recorded", &error);
                }
            });
        }
        let window = notice.kind == notices::WINDOW_ALARM;
        let for_zone = window
            || (notice.kind != notices::COMMAND_FAILURE
                && !notice.key.starts_with(notices::EMERGENCY_PREFIX));
        if for_zone && context.links().primary.is_some() {
            let context = context.clone();
            let notice = ha_notice(&notice);
            tokio::task::spawn_local(async move {
                let mut links = context.links();
                let prefix = &context.config.mqtt_prefix;
                if let Err(error) =
                    publish::send_zone_notice(&mut links, &notice, prefix, window).await
                {
                    failed(LOOP, "zone notice not sent", &error.0);
                }
            });
        }
    }
    Ok(!zones_failed && cleaned_up)
}

fn leadership_changed(holder: &str, leads: bool) {
    let message = if leads {
        "cluster: took over the active role"
    } else {
        "cluster: lost the active role -- now on standby"
    };
    log::write(Level::Info, LOOP, message, &[("instance", json!(holder))]);
}

/// Waits one interval, then one pass, until asked to stop. No error ends it.
async fn control_loop(context: Rc<Context>, mut stop: watch::Receiver<bool>) {
    let started = Timestamp::now();
    let mut schedule = Schedule {
        retention: started.checked_add(DAY).unwrap_or(started),
        meross: started,
        account: None,
        forecast: ForecastCache::new(
            context
                .config
                .forecast_url
                .as_deref()
                .unwrap_or(OPEN_METEO_URL),
        ),
    };
    let mut was_leader = false;
    match claim(&context.db, &context.holder).await {
        Ok(true) => {
            was_leader = true;
            leadership_changed(&context.holder, true);
        }
        Ok(false) => {}
        Err(error) => failed(
            LOOP,
            "cannot claim the active role before the first cycle -- the first pass tries \
             again",
            &error,
        ),
    }
    // While the database is away the last interval read still applies: a default here would
    // delay the recovery of an installation with a shorter one.
    let mut pause = DEFAULT_PAUSE;
    while !*stop.borrow() {
        let interval = interval_of(&context.db).await;
        pause = pause_after(&interval, pause);
        tokio::select! {
            () = tokio::time::sleep(pause) => {}
            _ = stop.changed() => break,
        }
        let pass = async {
            interval?;
            let now = Timestamp::now();
            let leads = claim(&context.db, &context.holder).await?;
            if leads != was_leader {
                leadership_changed(&context.holder, leads);
                was_leader = leads;
            }
            if !leads {
                return Ok(false);
            }
            one_cycle(&context, &mut schedule, now).await
        };
        match pass.await {
            Ok(true) => {
                if let Some(health) = &context.health {
                    health.cycle_completed(pause);
                }
            }
            Ok(false) => context.cycle_failed(),
            Err(error) => {
                context.cycle_failed();
                failed(
                    LOOP,
                    "control cycle failed -- another attempt follows",
                    &error,
                );
            }
        }
    }
}

/// One received message, in its own transaction.
async fn receive(
    context: &Context,
    ingest: &mut Ingest,
    message: Message,
    external: bool,
) -> Result<()> {
    let config = &context.config;
    let base = match (external, &config.external) {
        (true, Some(e)) => e.base_topic.clone(),
        _ => config.mqtt_base_topic.clone(),
    };
    let route = mqtt::route(
        &message.topic,
        &message.payload,
        &config.mqtt_prefix,
        &base,
        external,
        config.external.is_some(),
    );
    let now = Timestamp::now();
    match route {
        // The broker repeats a stored message on every connection. As a command it would undo
        // whatever was set in the meantime.
        Route::Command if message.retain => log::write(
            Level::Warning,
            "thermoctl.integrations.mqtt.client",
            "stored command not carried out; send commands without the retain flag",
            &[("topic", json!(message.topic))],
        ),
        Route::Command => command(context, &message, now).await?,
        Route::HealthResponse => {
            if let Some(health) = &context.health {
                health.coordinator_response(&message.payload);
            }
        }
        Route::NetworkMap | Route::Ignore => {}
        Route::Ingest {
            bridge_reachable,
            awake_device,
        } => {
            let notice = bridge_reachable.and_then(|online| {
                let before = context.bridge_reachable.replace(Some(online));
                if let Some(health) = &context.health {
                    health.coordinator_changed(online);
                }
                notices::bridge(before, online)
            });
            let prefix = config.external.as_ref().map(|e| e.device_prefix());
            let source = Source {
                base: &base,
                device_names: config
                    .external
                    .as_ref()
                    .filter(|_| external)
                    .map(|e| e.devices.as_slice()),
                device_prefix: prefix.as_deref().filter(|_| external).unwrap_or(""),
                retained: message.retain,
            };
            let mut tx = context.db.begin_for_writing().await?;
            ingest
                .process(
                    &mut tx,
                    &context.publish_config().zigbee_base,
                    &message.topic,
                    &message.payload,
                    &source,
                    now,
                )
                .await?;
            let mut deliver = None;
            if let Some(notice) = notice {
                let row = setting(&mut tx).await?;
                notices::audit(&mut tx, &notice, row.as_ref()).await?;
                if notices::deliverable(&mut tx, &notice, row.as_ref()).await? {
                    deliver = Some(notice.devices());
                }
            }
            tx.commit().await?;
            if let Some(name) = awake_device {
                // The device is awake for a moment only; the cycle would miss it.
                send_display_values(context, &name, now).await?;
            }
            if let Some(notice) = deliver {
                webhook::deliver(&context.db, config, &notice).await?;
            }
        }
    }
    Ok(())
}

/// The publication lock, only if this instance still leads once it has it: the wait for a
/// running cycle can outlast the lead.
async fn locked_while_leading(
    lock: &tokio::sync::Mutex<PublicationState>,
    leads: impl AsyncFnOnce() -> Result<bool>,
) -> Result<Option<tokio::sync::MutexGuard<'_, PublicationState>>> {
    let guard = lock.lock().await;
    Ok(leads().await?.then_some(guard))
}

/// Only the leading instance answers, as in the control cycle.
async fn send_display_values(context: &Context, name: &str, now: Timestamp) -> Result<()> {
    if context.links().primary.is_none() {
        return Ok(());
    }
    let mut tx = context.db.begin().await?;
    let integration = tx
        .first(Query::<Integration>::new().eq("code", "zigbee2mqtt"))
        .await?;
    let device = match integration {
        Some(integration) => {
            tx.first(
                Query::<Device>::new()
                    .eq("integration_id", integration.id)
                    .eq("external_id", name)
                    .eq("is_external_zigbee", false),
            )
            .await?
        }
        None => None,
    };
    let leads = rules::is_leader(&mut tx, &context.holder).await?;
    tx.rollback().await?;
    let Some(device) = device.filter(|_| leads) else {
        return Ok(());
    };
    let config = context.publish_config();
    let mut store = DbStore::new(&context.db, &config.zigbee_base, &context.holder);
    let mut links = context.links();
    let still_leading = locked_while_leading(&context.published, async || {
        let mut tx = context.db.begin().await?;
        let leads = rules::is_leader(&mut tx, &context.holder).await?;
        tx.rollback().await?;
        Ok(leads)
    });
    let Some(mut published) = still_leading.await? else {
        return Ok(());
    };
    publish::send_display_values_on_report(
        &mut store,
        &mut links,
        &mut published,
        &config,
        device.id,
        now,
    )
    .await
    .map_err(|error| AppError::data(error.to_string()))?;
    store.commit().await?;
    Ok(())
}

/// Runs `attempt`, and once more if it collided with somebody else (`app._handle_command`):
/// nothing of the failed transaction is left.
async fn retried_once<T>(
    sqlite: bool,
    topic: &str,
    mut attempt: impl AsyncFnMut() -> Result<T>,
) -> Result<T> {
    match attempt().await {
        Err(AppError::Database(error)) if error.is_collision(sqlite) => {
            log::write(
                Level::Info,
                LOGGER,
                "command collided with a concurrent change -- second attempt",
                &[("topic", json!(topic))],
            );
            attempt().await
        }
        done => done,
    }
}

/// One command in its own transaction; the zone it was addressed to.
async fn execute_command(
    context: &Context,
    message: &Message,
    now: Timestamp,
) -> Result<Option<i64>> {
    let config = context.publish_config();
    let mut tx = context.db.begin_for_writing().await?;
    let zone = commands::execute(
        &mut tx,
        &config.zigbee_base,
        &config.prefix,
        &message.topic,
        &message.payload,
        now,
    )
    .await?;
    tx.commit().await?;
    Ok(zone)
}

async fn report_zone(context: &Context, zone: i64) -> Result<()> {
    // Both instances of a cluster apply a command; only the leading one answers.
    let mut tx = context.db.begin().await?;
    let leads = rules::is_leader(&mut tx, &context.holder).await?;
    tx.rollback().await?;
    if !leads {
        return Ok(());
    }
    let config = context.publish_config();
    let mut store = DbStore::new(&context.db, &config.zigbee_base, &context.holder);
    let mut links = context.links();
    let zones = store.zones().await?;
    if let Some(zone) = zones.iter().find(|z| z.id == zone) {
        publish::send_zone_state(&mut store, &mut links, &config, zone, Timestamp::now())
            .await
            .map_err(|error| match error {
                publish::CycleError::Store(error) => error,
                other => AppError::data(other.to_string()),
            })?;
    }
    store.commit().await?;
    Ok(())
}

/// Executes one command, then reports its zone's state at once: the climate card waits for it.
async fn command(context: &Context, message: &Message, now: Timestamp) -> Result<()> {
    let sqlite = context.db.is_sqlite();
    let zone = retried_once(sqlite, &message.topic, async || {
        execute_command(context, message, now).await
    })
    .await?;
    let Some(zone) = zone else {
        return Ok(());
    };
    if context.links().primary.is_none() {
        return Ok(());
    }
    match report_zone(context, zone).await {
        // The command is committed and must not run a second time for the sake of its answer;
        // the next cycle reports the state.
        Err(AppError::Database(error)) if error.is_collision(sqlite) => {
            log::write(
                Level::Warning,
                LOGGER,
                "state after command not reported",
                &[
                    ("topic", json!(message.topic)),
                    ("error", json!(error.to_string())),
                ],
            );
            Ok(())
        }
        done => done,
    }
}

/// `switching_allowed` is the broker client's half of the first bolt.
fn client_config(
    config: &Config,
    health: bool,
    armed_at_startup: bool,
    external: bool,
) -> Option<ClientConfig> {
    let local_zigbee = config.external.is_none();
    if external {
        let e = config.external.as_ref()?;
        let password = e.password.clone().or_else(|| {
            let path = e.password_file.as_ref()?;
            match std::fs::read_to_string(path) {
                Ok(text) => Some(text.trim_end_matches(['\r', '\n']).to_owned().into_secret()),
                Err(error) => {
                    failed(LOGGER, "cannot read the MQTT password file", &error);
                    None
                }
            }
        });
        Some(ClientConfig {
            host: e.host.clone(),
            port: e.port,
            client_id: e.client_id.clone(),
            username: e.username.clone(),
            password,
            tls: e.tls.then(|| Tls {
                ca_cert: e.ca_cert.clone(),
            }),
            base: e.base_topic.clone(),
            external: Some(mqtt::External {
                devices: e.devices.clone(),
                allow_switching: e.allow_switching,
                device_prefix: e.device_prefix(),
            }),
            has_external: false,
            extra_subscriptions: Vec::new(),
            check_coordinator: health,
            switching_allowed: armed_at_startup,
        })
    } else {
        if !config.mqtt_enabled {
            return None;
        }
        Some(ClientConfig {
            host: config.mqtt_host.clone()?,
            port: config.mqtt_port,
            client_id: config.mqtt_client_id.clone(),
            username: config.mqtt_username.clone(),
            password: config.mqtt_password.clone(),
            tls: config.mqtt_tls.then(|| Tls {
                ca_cert: config.mqtt_ca_cert.clone(),
            }),
            base: config.mqtt_base_topic.clone(),
            external: None,
            has_external: !local_zigbee,
            extra_subscriptions: command_subscriptions(&config.mqtt_prefix).to_vec(),
            check_coordinator: health && local_zigbee && config.gateway_health_require_local_zigbee,
            switching_allowed: armed_at_startup,
        })
    }
}

/// One broker connection with the handling of its messages.
async fn broker(context: Rc<Context>, config: ClientConfig, external: bool) {
    let client = MqttClient::new(config, Timing::default());
    let slot = if external {
        &context.external
    } else {
        &context.primary
    };
    *slot.lock().unwrap_or_else(PoisonError::into_inner) = Some(client.handle());
    if external {
        *context.published.lock().await = PublicationState::default();
    }
    let mut ingest = Ingest::default();
    let carries_coordinator = external || context.config.external.is_none();
    client
        .run(
            async |message| {
                if let Err(error) = receive(&context, &mut ingest, message, external).await {
                    failed(
                        "thermoctl.integrations.mqtt.client",
                        "cannot process the MQTT message",
                        &error,
                    );
                }
            },
            |event| match event {
                Event::Connected => info("thermoctl.integrations.mqtt.client", "MQTT connected"),
                Event::Refused { topic } => log::write(
                    Level::Error,
                    "thermoctl.integrations.mqtt.client",
                    "the MQTT broker refused a subscription; check its permissions",
                    &[("topic", json!(topic))],
                ),
                Event::Lost { error, wait, .. } => {
                    if external {
                        context.bridge_reachable.set(None);
                    }
                    if let Some(health) = &context.health {
                        health.broker_disconnected(carries_coordinator);
                    }
                    log::write(
                        Level::Warning,
                        "thermoctl.integrations.mqtt.client",
                        "MQTT connection lost",
                        &[
                            ("error", json!(error.to_string())),
                            ("wait_s", json!(wait.as_secs())),
                        ],
                    );
                }
            },
        )
        .await;
}

/// Runs a task again whenever it ends, by return or by panic, with a growing pause.
pub async fn supervise<F>(name: &'static str, on_failure: impl Fn(), task: impl Fn() -> F)
where
    F: Future<Output = ()> + 'static,
{
    let mut delay = Duration::from_secs(1);
    loop {
        let started = tokio::time::Instant::now();
        // Aborting the supervisor aborts the task with it.
        let mut running = JoinSet::new();
        running.spawn_local(task());
        let ended = running.join_next().await;
        on_failure();
        let reason = match ended {
            Some(Err(error)) => error.to_string(),
            _ => "ended".to_owned(),
        };
        if started.elapsed() > LONGEST_RESTART_DELAY {
            delay = Duration::from_secs(1);
        }
        log::write(
            Level::Error,
            LOGGER,
            "background task ended -- restarting",
            &[
                ("task", json!(name)),
                ("reason", json!(reason)),
                ("wait_s", json!(delay.as_secs())),
            ],
        );
        tokio::time::sleep(delay).await;
        delay = delay.saturating_mul(2).min(LONGEST_RESTART_DELAY);
    }
}

/// Stable for the life of the process; random unless the operator names it.
fn instance_id(config: &Config) -> String {
    if let Some(id) = config.instance_id.clone().filter(|id| !id.is_empty()) {
        return id;
    }
    let mut bytes = [0_u8; 16];
    let read = std::fs::File::open(Path::new("/dev/urandom"))
        .and_then(|mut file| std::io::Read::read_exact(&mut file, &mut bytes));
    if read.is_err() {
        let seed = Timestamp::now().as_nanosecond() ^ i128::from(std::process::id()) << 64;
        bytes = seed.to_le_bytes();
    }
    bytes.iter().map(|byte| format!("{byte:02x}")).collect()
}

async fn shutdown_signal() {
    let interrupt = tokio::signal::ctrl_c();
    match signal(SignalKind::terminate()) {
        Ok(mut terminate) => {
            tokio::select! {
                _ = terminate.recv() => {}
                _ = interrupt => {}
            }
        }
        Err(error) => {
            failed(LOGGER, "cannot catch SIGTERM", &error);
            let _ = interrupt.await;
        }
    }
}

/// Computes every interval what would be decided and throws it away. No broker, no cloud, no
/// webhook, no claim on the lead and no write: Python stays the only one who does any of that.
async fn shadow(db: Db, config: Config) {
    info(LOGGER, "shadow run: nothing is sent and nothing is stored");
    let base = config
        .external
        .as_ref()
        .map_or(&config.mqtt_base_topic, |e| &e.base_topic)
        .clone();
    let pass = async {
        loop {
            let seconds = interval_of(&db).await.unwrap_or(DEFAULT_INTERVAL);
            tokio::time::sleep(Duration::from_secs(
                u64::try_from(seconds).unwrap_or(60).max(1),
            ))
            .await;
            let run = async {
                let mut tx = db.begin().await?;
                let controlled =
                    cycle::control(&mut tx, &base, Timestamp::now(), None, &|_| false).await?;
                tx.rollback().await?;
                Ok::<_, AppError>(controlled.map(|c| c.failed_zones.len()))
            };
            match run.await {
                Ok(Some(failed_zones)) => log::write(
                    Level::Info,
                    LOOP,
                    "shadow run: cycle computed",
                    &[("failed_zones", json!(failed_zones))],
                ),
                Ok(None) => info(LOOP, "shadow run: setup not finished"),
                Err(error) => failed(LOOP, "shadow cycle failed", &error),
            }
        }
    };
    tokio::select! {
        () = pass => {}
        () = shutdown_signal() => {}
    }
}

/// A failed read at start is an error, not "disarmed": the first bolt is read once, so a
/// process that went on would never switch. It exits and is restarted, like the Python service.
async fn serve(db: Db, config: Config) -> Result<()> {
    // One read for both: a passing fault between two could not be told from a stored value.
    let row = setting_row(&db).await?;
    let armed_at_startup = row.as_ref().is_some_and(|row| row.control_armed);
    let loop_needed = loop_needed(&config, &account_of(row, &config));
    let primary = Slot::default();
    let external = Slot::default();
    let local_zigbee = config.external.is_none();
    let require_local =
        local_zigbee && config.mqtt_enabled && config.gateway_health_require_local_zigbee;
    let health = config.gateway_health_port.map(|_| {
        let mut clients = Vec::new();
        if config.mqtt_enabled {
            clients.push(primary.clone());
        }
        if !local_zigbee {
            clients.push(external.clone());
        }
        Arc::new(Health::new(
            config.gateway_health_window_seconds,
            !local_zigbee || require_local,
            clients,
        ))
    });
    let context = Rc::new(Context {
        holder: instance_id(&config),
        armed_at_startup,
        primary,
        external,
        published: tokio::sync::Mutex::new(PublicationState::default()),
        health,
        in_flight: RefCell::new(BTreeSet::new()),
        bridge_reachable: Cell::new(None),
        meross: tokio::sync::Mutex::new(SessionCache::default()),
        db,
        config,
    });
    log::write(
        Level::Info,
        LOGGER,
        "Start",
        &[
            ("instance", json!(context.holder)),
            ("armed_at_startup", json!(armed_at_startup)),
            (
                "exact_columns",
                json!(thermoctl_control::storage::exact_columns()),
            ),
        ],
    );

    let mut tasks = JoinSet::new();
    for is_external in [false, true] {
        if let Some(client) = client_config(
            &context.config,
            context.health.is_some(),
            context.armed_at_startup,
            is_external,
        ) {
            let context = context.clone();
            let name = if is_external { "mqtt_external" } else { "mqtt" };
            tasks.spawn_local(async move {
                supervise(
                    name,
                    || {},
                    || broker(context.clone(), client.clone(), is_external),
                )
                .await;
            });
        }
    }
    if let (Some(health), Some(port)) = (context.health.clone(), context.config.gateway_health_port)
    {
        let h = health.clone();
        tasks.spawn_local(async move { h.listen(port).await });
        let (h, c) = (health.clone(), context.clone());
        tasks.spawn_local(async move { h.watch_database(&c.db).await });
        let (h, c) = (health.clone(), context.clone());
        tasks.spawn_local(async move { h.check_integrity(&c.db).await });
        let coordinator = if !local_zigbee {
            context
                .config
                .external
                .as_ref()
                .map(|e| (context.external.clone(), e.base_topic.clone()))
        } else {
            require_local.then(|| {
                (
                    context.primary.clone(),
                    context.config.mqtt_base_topic.clone(),
                )
            })
        };
        if let Some((slot, base)) = coordinator {
            tasks.spawn_local(async move { health.watch_coordinator(&slot, &base).await });
        }
    }

    let (stop, stopping) = watch::channel(false);
    let loop_context = context.clone();
    let failure_context = context.clone();
    let (done, mut ended) = mpsc::channel::<()>(1);
    let mut control = JoinSet::new();
    let regulate = async move {
        let receiver = stopping.clone();
        let task = move || {
            let context = loop_context.clone();
            let stop = receiver.clone();
            let done = done.clone();
            async move {
                control_loop(context, stop.clone()).await;
                if *stop.borrow() {
                    let _ = done.try_send(());
                    // An orderly end is not restarted.
                    std::future::pending::<()>().await;
                }
            }
        };
        supervise("control_loop", || failure_context.cycle_failed(), task).await;
    };
    if loop_needed {
        control.spawn_local(regulate);
    } else {
        info(
            LOGGER,
            "nothing to control -- no control loop, no claim on the lead",
        );
        drop(regulate);
    }

    shutdown_signal().await;
    info(LOGGER, "shutdown requested");
    let _ = stop.send(true);
    // The loop ends between two cycles; one that hangs is cut off.
    if tokio::time::timeout(SHUTDOWN_GRACE, ended.recv())
        .await
        .is_err()
    {
        log::write(
            Level::Warning,
            LOGGER,
            "control loop did not end in time -- aborted",
            &[],
        );
    }
    control.shutdown().await;
    tasks.shutdown().await;
    match tokio::time::timeout(
        Duration::from_secs(1),
        release(&context.db, &context.holder),
    )
    .await
    {
        Ok(Ok(())) => {}
        Ok(Err(error)) => failed(LOGGER, "active role not released", &error),
        Err(error) => failed(LOGGER, "active role not released", &error),
    }
    Ok(())
}

/// Runs until SIGTERM or SIGINT.
pub async fn run(db: Db, config: Config, shadow_run: bool) -> Result<()> {
    apply_column_rounding(&db);
    LocalSet::new()
        .run_until(async move {
            if shadow_run {
                shadow(db, config).await;
                Ok(())
            } else {
                serve(db, config).await
            }
        })
        .await
}

#[cfg(test)]
mod tests {
    use super::*;

    fn config_with(more: &[(&str, &str)]) -> Config {
        let mut vars = vec![
            ("THERMOCTL_DATABASE_URL", "sqlite://"),
            (
                "THERMOCTL_SECRET_KEY",
                "0123456789012345678901234567890123456789",
            ),
        ];
        vars.extend_from_slice(more);
        let vars = vars
            .into_iter()
            .map(|(name, value)| (name.to_owned(), value.to_owned()));
        Config::from_vars(vars, None).expect("configuration")
    }

    #[test]
    fn the_loop_runs_only_with_something_to_control() {
        let needed = |more: &[(&str, &str)], email: Option<&str>, password: Option<&str>| {
            let account = Account {
                api_base: String::new(),
                email: email.map(str::to_owned),
                password: password.map(|p| p.to_owned().into_secret()),
            };
            loop_needed(&config_with(more), &account)
        };
        assert!(!needed(&[], None, None));
        assert!(!needed(&[], Some("a"), None));
        assert!(!needed(&[], None, Some("b")));
        assert!(needed(&[], Some("a"), Some("b")));
        assert!(needed(
            &[("THERMOCTL_GATEWAY_HEALTH_PORT", "8001")],
            None,
            None
        ));
        assert!(needed(&[("THERMOCTL_MQTT_ENABLED", "true")], None, None));
        assert!(loop_needed(
            &config(true),
            &Account {
                api_base: String::new(),
                email: None,
                password: None,
            }
        ));
    }

    fn config(external: bool) -> Config {
        let mut vars = vec![
            ("THERMOCTL_MQTT_ENABLED", "true"),
            ("THERMOCTL_MQTT_HOST", "127.0.0.1"),
        ];
        if external {
            vars.push(("THERMOCTL_Z2M_EXTERNAL_HOST", "127.0.0.1"));
            vars.push(("THERMOCTL_Z2M_EXTERNAL_DEVICES", r#"["relay"]"#));
            vars.push(("THERMOCTL_Z2M_EXTERNAL_USERNAME", "u"));
        }
        config_with(&vars)
    }

    #[test]
    fn both_halves_of_the_first_bolt_follow_the_state_at_start() {
        for armed in [false, true] {
            for external in [false, true] {
                let config = config(external);
                assert_eq!(publish_config(&config, armed).armed_at_startup, armed);
                let client = |which| client_config(&config, false, armed, which);
                assert_eq!(client(false).expect("primary").switching_allowed, armed);
                if external {
                    assert_eq!(client(true).expect("external").switching_allowed, armed);
                }
            }
        }
    }

    #[test]
    fn a_collision_is_tried_exactly_once_more() {
        use thermoctl_db::Error as Db;
        let runtime = runtime();
        // (error of every attempt up to `failures`, SQLite, failures) -> (attempts, succeeded)
        let run = |error: Db, sqlite: bool, failures: usize| {
            let mut attempts = 0;
            let done = runtime.block_on(retried_once(sqlite, "t", async || {
                attempts += 1;
                if attempts <= failures {
                    Err(AppError::Database(error.clone()))
                } else {
                    Ok(())
                }
            }));
            (attempts, done.is_ok())
        };
        for error in [Db::Busy, Db::Conflict, Db::UniqueViolation(String::new())] {
            for sqlite in [false, true] {
                assert_eq!(run(error.clone(), sqlite, 1), (2, true), "{error:?}");
                assert_eq!(run(error.clone(), sqlite, 2), (2, false), "{error:?}");
            }
        }
        let broken = Db::ForeignKeyViolation(String::new());
        assert_eq!(run(broken.clone(), false, 1), (2, true));
        assert_eq!(run(broken, true, 1), (1, false));
        assert_eq!(run(Db::Database(String::new()), false, 1), (1, false));
        assert_eq!(run(Db::Busy, false, 0), (1, true));
    }

    fn runtime() -> tokio::runtime::Runtime {
        tokio::runtime::Builder::new_current_thread()
            .enable_time()
            .build()
            .expect("runtime")
    }

    #[test]
    fn notices_survive_a_lookup_that_cannot_be_made() {
        let notice = Notice {
            key: "sensor:1".to_owned(),
            severity: "stoerung",
            title: "t".to_owned(),
            text: "x".to_owned(),
            kind: notices::WINDOW_ALARM,
        };
        let lost = Err(thermoctl_db::Error::Connect("gone".to_owned()));
        let (flagged, emergencies) =
            runtime().block_on(delivery_flags(lost, None, vec![notice], Vec::new()));
        assert_eq!(flagged.len(), 1);
        assert!(flagged[0].1);
        assert!(emergencies.is_empty());
    }

    #[test]
    fn a_panic_while_sending_frees_the_episode() {
        let in_flight = RefCell::new(BTreeSet::from([1, 2]));
        let ended = std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| {
            let _sending = Sending {
                in_flight: &in_flight,
                episode: 1,
            };
            panic!("the send failed");
        }));
        assert!(ended.is_err());
        assert_eq!(*in_flight.borrow(), BTreeSet::from([2]));
    }

    #[test]
    fn a_lead_lost_while_waiting_for_the_publication_lock_is_noticed() {
        runtime().block_on(async {
            let lock = tokio::sync::Mutex::new(PublicationState::default());
            let leading = Cell::new(true);
            let held = lock.lock().await;
            let waiting = locked_while_leading(&lock, async || Ok(leading.get()));
            // The lead is lost while the cycle still holds the lock.
            let lose = async {
                leading.set(false);
                drop(held);
            };
            let (got, ()) = tokio::join!(biased; waiting, lose);
            assert!(got.expect("asked").is_none());
            let got = locked_while_leading(&lock, async || Ok(true)).await;
            assert!(got.expect("asked").is_some());
        });
    }

    #[test]
    fn a_task_that_panicked_runs_again() {
        let runs = Rc::new(Cell::new(0));
        let failures = Rc::new(Cell::new(0));
        let (seen_runs, seen_failures) = (runs.clone(), failures.clone());
        LocalSet::new().block_on(&runtime(), async move {
            let counted = seen_failures.clone();
            let task = move || {
                let runs = seen_runs.clone();
                async move {
                    runs.set(runs.get() + 1);
                    assert!(runs.get() > 1, "the first run fails");
                    std::future::pending::<()>().await;
                }
            };
            let supervisor = tokio::task::spawn_local(supervise(
                "t",
                move || counted.set(counted.get() + 1),
                task,
            ));
            let deadline = tokio::time::Instant::now() + Duration::from_secs(10);
            while runs.get() < 2 && tokio::time::Instant::now() < deadline {
                tokio::time::sleep(Duration::from_millis(50)).await;
            }
            supervisor.abort();
            assert_eq!(runs.get(), 2, "not restarted");
        });
        assert_eq!(failures.get(), 1);
    }

    #[test]
    fn the_clean_up_opens_only_when_due_and_its_failure_is_retried() {
        let now = Timestamp::UNIX_EPOCH;
        let later = now.checked_add(DAY).expect("later");
        runtime().block_on(async {
            let mut due = later;
            let untouched = async || panic!("not due");
            assert!(clean_up_if_due(&mut due, now, untouched).await);
            assert_eq!(due, later);
            let mut due = now;
            let failing = async || Err(AppError::data("away"));
            assert!(!clean_up_if_due(&mut due, now, failing).await);
            assert_eq!(due, now, "tried again with the next cycle");
            assert!(clean_up_if_due(&mut due, now, async || Ok(())).await);
            assert_eq!(due, later);
        });
    }

    #[test]
    fn a_failed_read_keeps_the_last_interval() {
        let second = Duration::from_secs(1);
        assert_eq!(pause_after(&Ok(30), second), Duration::from_secs(30));
        assert_eq!(pause_after(&Err(AppError::data("away")), second), second);
        assert_eq!(pause_after(&Ok(0), DEFAULT_PAUSE), second);
    }
}
