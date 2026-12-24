//! Local confirmation for an updater (`services/gateway_health.py`): one JSON line per connection
//! on a loopback port.

use std::sync::{Arc, Mutex, PoisonError};
use std::time::{Duration, Instant};

use serde_json::Value;
use thermoctl_db::{Db, SchemaState};
use thermoctl_devices::mqtt::Handle;
use thermoctl_devices::topics::health_request_topic;
use tokio::io::AsyncWriteExt;
use tokio::net::TcpListener;

use crate::log::{self, Level};

const LOGGER: &str = "thermoctl.services.gateway_health";
const DATABASE_POLL: Duration = Duration::from_secs(1);
const DATABASE_MAX_AGE: Duration = Duration::from_secs(3);
const COORDINATOR_POLL: Duration = Duration::from_secs(10);
const COORDINATOR_MAX_AGE: Duration = Duration::from_secs(25);

/// The broker connections of this process, replaced when a client is restarted.
pub type Slot = Arc<Mutex<Option<Handle>>>;

pub fn current(slot: &Slot) -> Option<Handle> {
    slot.lock().unwrap_or_else(PoisonError::into_inner).clone()
}

#[derive(Default)]
struct Seen {
    coordinator_online: bool,
    coordinator_until: Option<Instant>,
    transaction: Option<String>,
    good_since: Option<Instant>,
    cycles: u8,
    cycle_until: Option<Instant>,
    database_until: Option<Instant>,
    integrity: bool,
}

pub struct Health {
    window: Duration,
    require_coordinator: bool,
    clients: Vec<Slot>,
    seen: Mutex<Seen>,
}

impl Health {
    pub fn new(window_seconds: i64, require_coordinator: bool, clients: Vec<Slot>) -> Self {
        Self {
            window: Duration::from_secs(u64::try_from(window_seconds).unwrap_or(0)),
            require_coordinator,
            clients,
            seen: Mutex::new(Seen::default()),
        }
    }

    fn with<T>(&self, change: impl FnOnce(&mut Seen) -> T) -> T {
        change(&mut self.seen.lock().unwrap_or_else(PoisonError::into_inner))
    }

    /// The status line. A deadline that has passed resets the observation window.
    pub fn sample(&self) -> String {
        let connected = self
            .clients
            .iter()
            .all(|slot| current(slot).is_some_and(|handle| handle.connected()));
        self.with(|seen| {
            let now = Instant::now();
            let before = |deadline: Option<Instant>| deadline.is_some_and(|until| now < until);
            let checks = [
                ("database", before(seen.database_until)),
                ("integrity", seen.integrity),
                ("cycles", seen.cycles >= 2 && before(seen.cycle_until)),
                ("broker", connected),
                (
                    "coordinator",
                    !self.require_coordinator
                        || (seen.coordinator_online && before(seen.coordinator_until)),
                ),
            ];
            let status = if checks.iter().any(|(_, ok)| !ok) {
                seen.good_since = None;
                "unhealthy"
            } else if now.duration_since(*seen.good_since.get_or_insert(now)) < self.window {
                "observing"
            } else {
                "healthy"
            };
            let checks: Vec<String> = checks
                .iter()
                .map(|(name, ok)| format!("\"{name}\": {ok}"))
                .collect();
            format!(
                "{{\"status\": \"{status}\", \"checks\": {{{}}}}}",
                checks.join(", ")
            )
        })
    }

    pub fn cycle_completed(&self, interval: Duration) {
        self.sample();
        self.with(|seen| {
            seen.cycles = seen.cycles.saturating_add(1).min(2);
            seen.cycle_until = Instant::now().checked_add(interval.saturating_mul(2));
        });
        self.sample();
    }

    pub fn cycle_failed(&self) {
        self.with(|seen| {
            seen.cycle_until = None;
            seen.good_since = None;
        });
    }

    pub fn coordinator_changed(&self, online: bool) {
        self.with(|seen| {
            seen.coordinator_online = online;
            if !online {
                seen.coordinator_until = None;
                seen.transaction = None;
            }
        });
        self.sample();
    }

    pub fn broker_disconnected(&self, carries_coordinator: bool) {
        if carries_coordinator {
            self.coordinator_changed(false);
        }
        self.with(|seen| seen.good_since = None);
    }

    pub fn coordinator_response(&self, payload: &[u8]) {
        if payload.len() > 4096 {
            return;
        }
        let Ok(response) = serde_json::from_slice::<Value>(payload) else {
            return;
        };
        let healthy = response["status"] == "ok" && response["data"]["healthy"] == true;
        let matched = self.with(|seen| {
            let asked = seen.transaction.as_deref();
            if asked.is_none() || response["transaction"].as_str() != asked {
                return false;
            }
            seen.transaction = None;
            seen.coordinator_until = healthy
                .then(|| Instant::now().checked_add(COORDINATOR_MAX_AGE))
                .flatten();
            true
        });
        if matched {
            self.sample();
        }
    }

    pub async fn watch_database(&self, db: &Db) {
        loop {
            let started = Instant::now();
            let current = matches!(db.recheck_schema().await, Ok(SchemaState::Current));
            self.sample();
            // Coverage counts from the start of the check: a slow answer must not extend it.
            self.with(|seen| {
                seen.database_until = current
                    .then(|| started.checked_add(DATABASE_MAX_AGE))
                    .flatten();
            });
            self.sample();
            tokio::time::sleep(DATABASE_POLL).await;
        }
    }

    /// Once per start: a damaged SQLite file is never confirmed.
    pub async fn check_integrity(&self, db: &Db) {
        let result = loop {
            match db.quick_check().await {
                Ok(result) => break result,
                Err(thermoctl_db::Error::Busy) => tokio::time::sleep(DATABASE_POLL).await,
                Err(error) => break vec![error.to_string()],
            }
        };
        let intact = result == ["ok"];
        self.with(|seen| seen.integrity = intact);
        if intact {
            log::write(Level::Info, LOGGER, "SQLite-quick_check ohne Befund", &[]);
        } else {
            let found: Vec<&str> = result.iter().take(5).map(String::as_str).collect();
            let message = format!(
                "SQLite-quick_check meldet eine Beschädigung: {}",
                found.join("; ")
            );
            log::write(Level::Error, LOGGER, &message, &[]);
        }
        std::future::pending::<()>().await;
    }

    pub async fn watch_coordinator(&self, client: &Slot, base: &str) {
        let topic = health_request_topic(base);
        let mut number: u64 = 0;
        loop {
            if let Some(handle) = current(client).filter(Handle::connected)
                && self.with(|seen| seen.coordinator_online)
            {
                number = number.wrapping_add(1);
                let asked = format!("{:x}{number:016x}", std::process::id());
                let request = format!("{{\"transaction\": \"{asked}\"}}");
                self.with(|seen| seen.transaction = Some(asked));
                handle.publish(&topic, &request, false, false).await;
            }
            tokio::time::sleep(COORDINATOR_POLL).await;
        }
    }

    /// Without the port the update is not confirmed, but heating control still starts.
    pub async fn listen(&self, port: u16) {
        let listener = match TcpListener::bind(("127.0.0.1", port)).await {
            Ok(listener) => listener,
            Err(error) => {
                let message =
                    format!("Lokaler Prüfanschluss auf Port {port} konnte nicht geöffnet werden");
                log::write(
                    Level::Error,
                    LOGGER,
                    &message,
                    &[("error", error.to_string().into())],
                );
                return std::future::pending().await;
            }
        };
        loop {
            match listener.accept().await {
                Ok((mut stream, _)) => {
                    let line = self.sample() + "\n";
                    // A reader that never reads must not hold the port.
                    let _ = tokio::time::timeout(Duration::from_secs(1), async {
                        stream.write_all(line.as_bytes()).await?;
                        stream.shutdown().await
                    })
                    .await;
                }
                Err(_) => tokio::time::sleep(DATABASE_POLL).await,
            }
        }
    }
}
