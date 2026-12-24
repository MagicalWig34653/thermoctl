//! Slows down guessing: every failure doubles the wait of the next attempt, up to five seconds.
//!
//! In memory and without a lockout, as in Python: locking an account would mostly lock out its
//! owner.

use std::collections::{BTreeMap, HashMap};
use std::sync::{Mutex, MutexGuard, PoisonError};
use std::time::Duration;

/// Whoever types invented names chooses the keys, so the memory for them is bounded.
pub const MAX_ENTRIES: usize = 1024;
/// Without this bound, parallel attempts would all wait the same second and all get their guess.
pub const MAX_PARALLEL_ATTEMPTS: u32 = 5;
const LONGEST_WAIT: u32 = 5;

/// More attempts at once than [`MAX_PARALLEL_ATTEMPTS`]. None was carried out or counted.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct TooManyAttempts;

#[derive(Default)]
struct State {
    /// Failures and the place in `order`.
    failures: HashMap<String, (u32, u64)>,
    order: BTreeMap<u64, String>,
    next: u64,
    running: HashMap<String, u32>,
}

impl State {
    fn remember(&mut self, key: &str, failures: u32) {
        if let Some((count, _)) = self.failures.get_mut(key) {
            *count = failures;
            return;
        }
        self.failures.insert(key.to_owned(), (failures, self.next));
        self.order.insert(self.next, key.to_owned());
        self.next += 1;
        while self.failures.len() > MAX_ENTRIES {
            if let Some((_, oldest)) = self.order.pop_first() {
                self.failures.remove(&oldest);
            }
        }
    }
}

/// One per process, shared by sign-in and password change.
pub struct Throttle {
    second: Duration,
    state: Mutex<State>,
}

impl Default for Throttle {
    fn default() -> Self {
        Self::with_second(Duration::from_secs(1))
    }
}

impl Throttle {
    /// For tests, which cannot wait for real seconds.
    pub fn with_second(second: Duration) -> Self {
        Self {
            second,
            state: Mutex::default(),
        }
    }

    fn state(&self) -> MutexGuard<'_, State> {
        self.state.lock().unwrap_or_else(PoisonError::into_inner)
    }

    pub fn failures(&self, key: &str) -> u32 {
        self.state()
            .failures
            .get(key)
            .map_or(0, |(count, _)| *count)
    }

    pub fn remembered(&self) -> usize {
        self.state().failures.len()
    }

    /// Counts an attempt as failed, then waits. Do the check while holding what this returns
    /// and call [`Attempt::succeeded`] if it passed.
    ///
    /// Counted before the wait: parallel attempts would otherwise all see the same count.
    pub async fn attempt(&self, key: &str) -> Result<Attempt<'_>, TooManyAttempts> {
        let failures = {
            let mut state = self.state();
            let running = state.running.entry(key.to_owned()).or_default();
            if *running >= MAX_PARALLEL_ATTEMPTS {
                return Err(TooManyAttempts);
            }
            *running += 1;
            let failures = state.failures.get(key).map_or(0, |(count, _)| *count);
            state.remember(key, failures.saturating_add(1));
            failures
        };
        let attempt = Attempt {
            throttle: self,
            key: key.to_owned(),
        };
        let wait = 1u32.checked_shl(failures).unwrap_or(LONGEST_WAIT);
        tokio::time::sleep(self.second * wait.clamp(1, LONGEST_WAIT)).await;
        Ok(attempt)
    }
}

/// One attempt under way.
pub struct Attempt<'a> {
    throttle: &'a Throttle,
    key: String,
}

impl Attempt<'_> {
    pub fn succeeded(&self) {
        self.throttle.state().remember(&self.key, 0);
    }
}

impl Drop for Attempt<'_> {
    fn drop(&mut self) {
        let mut state = self.throttle.state();
        if let Some(running) = state.running.get_mut(&self.key) {
            *running -= 1;
            if *running == 0 {
                state.running.remove(&self.key);
            }
        }
    }
}
