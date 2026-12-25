//! From the decisions of the control core to the messages on the wire (`services/publishing.py`,
//! `integrations/actuators.py`), as a state machine between a [`Store`] and an [`Actuator`].
//!
//! **Arming.** A message that moves something leaves only if all of these hold, each asked
//! immediately before it would be sent: the setting row exists, `control_armed` is set and this
//! instance holds the cluster claim. The second bolt, "was armed when the process started",
//! is the client's own for MQTT and [`Config::armed_at_startup`] for Meross. The default of
//! everything is the dry run.

pub mod actuator;
pub mod rules;
pub mod store;

use std::collections::{BTreeMap, BTreeSet, HashMap};
use std::fmt;

use jiff::SignedDuration;
use thermoctl_control::config::ThermostatMode;
use thermoctl_control::emergency::actuator_plan::{
    Action, plan_restore, plan_switch, plan_thermostat,
};
use thermoctl_control::emergency::cycle::{CycleInput, CycleState, Phase};
use thermoctl_types::{Decimal, Timestamp};

use crate::parameters::PARAMETERS;
use crate::pyjson::{Json, python_str, quoted};
use crate::topics::{self, TopicError};
use crate::{channels, discovery, identity, payloads};
use actuator::{Actuator, Link, MerossAnswer, Publication, SendError};
use store::{
    ChannelValue, Command, Decision, Device, EmergencyInputs, EmergencyRow, Notice, Outcome, Store,
    Zone,
};

const TOGGLE_CHANNEL: i64 = 0;
const REJECTED: &str = "MQTT-Client hat die Veröffentlichung abgewiesen";
const DISPLAY_RESEND_MIN_INTERVAL: SignedDuration = SignedDuration::from_secs(60);

#[derive(Debug, Clone)]
pub struct Config {
    /// Prefix of our own topics.
    pub prefix: String,
    /// Base topic of the Zigbee2MQTT the devices are on (the external one if configured).
    pub zigbee_base: String,
    /// `external_id` prefix of the external Zigbee2MQTT devices, if one is configured.
    pub external_device_prefix: Option<String>,
    /// `control_armed` as it stood when the process started.
    pub armed_at_startup: bool,
}

/// What this run of the process has sent. Empty after a restart, so the first cycle sends all.
#[derive(Debug, Default)]
pub struct PublicationState {
    pub registered: BTreeMap<i64, Vec<String>>,
    pub service_registered: bool,
    pub removed: BTreeSet<i64>,
    pub external_generation: u64,
    pub controller_values: HashMap<i64, ChannelValue>,
    pub display_resent_at: HashMap<i64, Timestamp>,
    /// Per valve: payload, armed and outcome last logged.
    pub valve_commands: HashMap<i64, (String, bool, Outcome)>,
    /// Zones whose valves currently get no room temperature.
    pub unfed_zones: BTreeSet<i64>,
    /// Per relay or switched valve: heating, armed and outcome last logged.
    pub switch_commands: HashMap<i64, (bool, bool, Outcome)>,
    pub command_failures: HashMap<i64, bool>,
}

#[derive(Debug)]
pub enum CycleError<E> {
    Store(E),
    Topic(TopicError),
    Send(SendError),
}

impl<E: fmt::Display> fmt::Display for CycleError<E> {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            Self::Store(e) => write!(f, "database: {e}"),
            Self::Topic(e) => e.fmt(f),
            Self::Send(e) => f.write_str(&e.0),
        }
    }
}

impl<E: fmt::Debug + fmt::Display> std::error::Error for CycleError<E> {}

impl<E> From<TopicError> for CycleError<E> {
    fn from(error: TopicError) -> Self {
        Self::Topic(error)
    }
}

impl<E> From<SendError> for CycleError<E> {
    fn from(error: SendError) -> Self {
        Self::Send(error)
    }
}

/// What one cycle did, for the caller to log and deliver.
#[derive(Debug, Default, PartialEq, Eq)]
pub struct Report {
    pub sent: usize,
    pub notices: Vec<Notice>,
    /// Write channels that were not sent: device name, property and why.
    pub blocked_channels: Vec<(String, String, String)>,
}

/// The result of one switching attempt. No error and not executed: withheld.
struct Attempt {
    executed: bool,
    error: Option<String>,
    session_fault: bool,
}

impl Attempt {
    const WITHHELD: Self = Self {
        executed: false,
        error: None,
        session_fault: false,
    };

    fn failed(error: impl Into<String>) -> Self {
        Self {
            error: Some(error.into()),
            ..Self::WITHHELD
        }
    }

    fn outcome(&self) -> Outcome {
        match (self.executed, &self.error) {
            (true, _) => Outcome::Executed,
            (false, None) => Outcome::Suppressed,
            (false, Some(_)) => Outcome::Failed,
        }
    }
}

/// The text Python writes for a value; empty for none.
fn flag(value: bool) -> String {
    if value { "true" } else { "false" }.to_owned()
}

fn number_text(value: Option<Decimal>) -> String {
    value.map(|v| v.to_string()).unwrap_or_default()
}

/// Python's `isoformat()` of a time in UTC.
fn isoformat(value: Option<Timestamp>) -> String {
    let Some(value) = value else {
        return String::new();
    };
    let time = value.to_zoned(jiff::tz::TimeZone::UTC).datetime();
    let micro = time.subsec_nanosecond() / 1000;
    let fraction = if micro == 0 {
        String::new()
    } else {
        format!(".{micro:06}")
    };
    format!("{}{fraction}+00:00", time.strftime("%Y-%m-%dT%H:%M:%S"))
}

fn set_topic(base: &str, device: &Device) -> String {
    let address = identity::publish_address(&device.external_id, device.is_external_zigbee);
    format!("{}/{address}/set", base.trim_end_matches('/'))
}

fn discovery_messages(
    zone_id: i64,
    name: &str,
    modes: &[store::Mode],
    prefix: &str,
) -> Result<Vec<discovery::Message>, TopicError> {
    use discovery::Moment;
    let mut messages = vec![
        discovery::zone(zone_id, name, prefix)?,
        discovery::boost(zone_id, name, prefix)?,
        discovery::cancel_override(zone_id, name, prefix)?,
        discovery::override_active(zone_id, name, prefix)?,
        discovery::fault_notice(zone_id, name, prefix)?,
        discovery::window_alarm(zone_id, name, prefix)?,
        discovery::window_temperature_detected(zone_id, name, prefix)?,
        discovery::timestamp(
            zone_id,
            name,
            Moment::LastSwitch,
            "Letzte Schaltung",
            prefix,
        )?,
        discovery::timestamp(
            zone_id,
            name,
            Moment::NextSwitch,
            "Nächster Moduswechsel",
            prefix,
        )?,
    ];
    for mode in modes {
        messages.push(discovery::mode(zone_id, name, mode.id, &mode.name, prefix)?);
    }
    for description in &PARAMETERS {
        messages.push(discovery::parameter(
            zone_id,
            name,
            discovery::Parameter {
                name: description.name,
                label: description.label,
                minimum: description.minimum,
                maximum: description.maximum,
                step: description.step,
                unit: description.unit,
            },
            prefix,
        )?);
    }
    Ok(messages)
}

struct Run<'a, S: Store, A: Actuator> {
    store: &'a mut S,
    actuator: &'a mut A,
    state: &'a mut PublicationState,
    config: &'a Config,
    now: Timestamp,
    source: &'a str,
    report: Report,
}

type Step<S, T = ()> = Result<T, CycleError<<S as Store>::Error>>;

impl<S: Store, A: Actuator> Run<'_, S, A> {
    fn db<T>(result: Result<T, S::Error>) -> Step<S, T> {
        result.map_err(CycleError::Store)
    }

    async fn commit(&mut self) -> Step<S> {
        Self::db(self.store.commit().await)
    }

    /// The runtime bolts, read fresh on every call.
    async fn switching_allowed(&mut self) -> Step<S, bool> {
        let armed = Self::db(self.store.settings().await)?.is_some_and(|s| s.control_armed);
        Ok(armed && Self::db(self.store.is_leader().await)?)
    }

    /// A retained state or registration on the primary broker; moves nothing.
    async fn announce(&mut self, topic: String, payload: String) -> Step<S, bool> {
        self.commit().await?;
        let publication = Publication {
            topic,
            payload,
            switches: false,
            retained: true,
        };
        Ok(self.actuator.publish(Link::Primary, publication).await?)
    }

    /// The one way a message that moves something leaves over MQTT.
    async fn command_mqtt(&mut self, topic: String, payload: String) -> Step<S, Attempt> {
        if !self.switching_allowed().await? {
            return Ok(Attempt::WITHHELD);
        }
        self.commit().await?;
        let publication = Publication {
            topic,
            payload,
            switches: true,
            retained: false,
        };
        Ok(
            match self.actuator.publish(Link::Devices, publication).await {
                Ok(true) => Attempt {
                    executed: true,
                    ..Attempt::WITHHELD
                },
                Ok(false) => Attempt::failed(REJECTED),
                Err(error) => Attempt::failed(error.0),
            },
        )
    }

    /// The one way a command leaves for a Meross socket.
    async fn command_meross(&mut self, device_uuid: &str, on: bool) -> Step<S, Attempt> {
        if !self.config.armed_at_startup
            || !self.actuator.has_primary()
            || !self.switching_allowed().await?
        {
            return Ok(Attempt::WITHHELD);
        }
        if !self.actuator.meross_available() {
            let reason = "Keine gültige Meross-Sitzung vorhanden";
            return Ok(Attempt::failed(match self.actuator.meross_rejection() {
                Some(why) => format!("{reason} ({why})"),
                None => reason.to_owned(),
            }));
        }
        self.commit().await?;
        let payload = payloads::toggle(TOGGLE_CHANNEL, on);
        Ok(
            match self.actuator.meross_toggle(device_uuid, payload).await {
                Ok(answer) => confirmed(&answer, on),
                Err(fault) => Attempt {
                    session_fault: fault.session,
                    ..Attempt::failed(fault.message)
                },
            },
        )
    }

    async fn note_outcome(&mut self, device: &Device, outcome: Outcome) {
        if outcome == Outcome::Suppressed {
            return;
        }
        let failed = outcome == Outcome::Failed;
        let before = self.state.command_failures.insert(device.id, failed);
        if let Some(notice) = rules::command_failure_notice(device, before, failed) {
            self.store.record_notice(&notice).await;
            self.report.notices.push(notice);
        }
    }

    #[allow(clippy::too_many_arguments)]
    async fn record(
        &mut self,
        zone: &Zone,
        device: &Device,
        command: &'static str,
        payload: String,
        outcome: Outcome,
        error: Option<String>,
        reason: &str,
    ) {
        self.store
            .record_command(Command {
                sent_at: self.now,
                source: self.source.to_owned(),
                zone_id: zone.id,
                zone_name: zone.name.clone(),
                device_id: device.id,
                device_name: device.name.clone(),
                command,
                payload,
                outcome,
                error: error.filter(|_| outcome == Outcome::Failed),
                reason: reason.to_owned(),
            })
            .await;
    }

    fn invalidate(&mut self, device_id: i64) {
        self.state.valve_commands.remove(&device_id);
        self.state.switch_commands.remove(&device_id);
    }

    async fn primary_state(&mut self, zones: &[Zone]) -> Step<S> {
        let prefix = self.config.prefix.clone();
        let armed = self.switching_allowed().await?;
        // Availability first: whatever comes next is current.
        if self
            .announce(topics::availability_topic(&prefix)?, "online".to_owned())
            .await?
        {
            self.report.sent += 1;
        }
        if !self.state.service_registered {
            let mut registered = true;
            for message in [discovery::armed(&prefix)?, discovery::outdoor(&prefix)?] {
                if self.announce(message.topic, message.payload).await? {
                    self.report.sent += 1;
                } else {
                    registered = false;
                }
            }
            self.state.service_registered = registered;
        }
        if self
            .announce(topics::armed_topic(&prefix)?, flag(armed))
            .await?
        {
            self.report.sent += 1;
        }
        if Self::db(self.store.settings().await)?.is_some() {
            let outdoor = number_text(Self::db(self.store.outdoor_temperature(self.now).await)?);
            // An empty payload would delete the retained message.
            if !outdoor.is_empty()
                && self
                    .announce(topics::outdoor_topic(&prefix)?, outdoor)
                    .await?
            {
                self.report.sent += 1;
            }
        }
        let modes = Self::db(self.store.modes().await)?;
        for zone in zones {
            self.register(zone, &modes, &prefix).await?;
        }
        self.deregister(zones, &modes, &prefix).await?;
        for zone in zones {
            self.zone_state(zone, &modes).await?;
        }
        Ok(())
    }

    async fn register(&mut self, zone: &Zone, modes: &[store::Mode], prefix: &str) -> Step<S> {
        self.state.registered.entry(zone.id).or_default();
        for message in discovery_messages(zone.id, &zone.name, modes, prefix)? {
            if self.state.registered[&zone.id].contains(&message.topic) {
                continue;
            }
            let topic = message.topic.clone();
            if self.announce(message.topic, message.payload).await? {
                self.state
                    .registered
                    .entry(zone.id)
                    .or_default()
                    .push(topic);
                self.report.sent += 1;
            }
        }
        Ok(())
    }

    /// The only reason to deregister: the zone does not exist any more.
    async fn deregister(&mut self, zones: &[Zone], modes: &[store::Mode], prefix: &str) -> Step<S> {
        let mut gone = Self::db(self.store.deleted_zones().await)?;
        gone.extend(self.state.registered.keys());
        for zone in zones {
            gone.remove(&zone.id);
        }
        gone.retain(|id| !self.state.removed.contains(id));
        for zone_id in gone {
            let mut wanted: BTreeSet<String> = self
                .state
                .registered
                .get(&zone_id)
                .into_iter()
                .flatten()
                .cloned()
                .collect();
            wanted.extend(
                discovery_messages(zone_id, "-", modes, prefix)?
                    .into_iter()
                    .map(|m| m.topic),
            );
            let mut sent = 0;
            for topic in &wanted {
                if self.announce(topic.clone(), String::new()).await? {
                    sent += 1;
                }
            }
            self.report.sent += sent;
            if sent == wanted.len() {
                self.state.removed.insert(zone_id);
                self.state.registered.remove(&zone_id);
            }
        }
        Ok(())
    }

    async fn zone_state(&mut self, zone: &Zone, modes: &[store::Mode]) -> Step<S> {
        let prefix = self.config.prefix.clone();
        let topic = topics::state_topics(zone.id, &prefix)?;
        let view = Self::db(self.store.zone_view(zone.id, self.now).await)?;
        let mut values = vec![
            (topic.current_temperature, number_text(view.temperature_c)),
            (topic.setpoint, view.setpoint_c.to_string()),
            (topic.operating_mode, zone.operating_mode.clone()),
            (
                topic.sensor_state,
                view.sensor_status
                    .unwrap_or_else(|| "keine_quelle".to_owned()),
            ),
            (
                topic.would_heat,
                view.latest_decision
                    .map(|(heat, _)| flag(heat))
                    .unwrap_or_default(),
            ),
            (topic.last_switch, isoformat(view.last_switch)),
            (topic.next_switch, isoformat(view.next_switch)),
            (topic.override_active, flag(view.override_active)),
            (
                topic.window_open_by_temperature,
                flag(view.window_open_by_temperature),
            ),
        ];
        for mode in modes {
            values.push((
                topics::mode_topics(zone.id, mode.id, &prefix)?.0,
                number_text(view.mode_setpoints.get(&mode.id).copied()),
            ));
        }
        for description in &PARAMETERS {
            values.push((
                topics::parameter_topics(zone.id, description.name, &prefix)?.0,
                view.parameters
                    .get(description.name)
                    .cloned()
                    .unwrap_or_default(),
            ));
        }
        for (topic, value) in values {
            if !value.is_empty() && self.announce(topic, value).await? {
                self.report.sent += 1;
            }
        }
        Ok(())
    }

    /// Changed display values; one that can move something only from an armed plant.
    async fn controller_channels(&mut self) -> Step<S> {
        let channels = Self::db(self.store.write_channels(self.now).await)?;
        for channel in &channels {
            let Some(device) = Self::db(self.store.device(channel.device_id).await)? else {
                continue;
            };
            // An external Zigbee2MQTT takes switching commands of the control loop only.
            if device.is_external_zigbee {
                continue;
            }
            if let Some(why) =
                channels::write_block(&device, &channel.property_name, &channel.kind, &[])
            {
                self.report.blocked_channels.push((
                    device.name.clone(),
                    channel.property_name.clone(),
                    why,
                ));
                continue;
            }
            let moves = channels::field_moves(&device, &channel.property_name);
            if moves && !self.switching_allowed().await? {
                // Forgotten, so that the value goes out as soon as the plant is armed.
                self.state.controller_values.remove(&channel.id);
                continue;
            }
            let Some(value) = &channel.value else {
                continue;
            };
            if self.state.controller_values.get(&channel.id) == Some(value) {
                continue;
            }
            let own_switch = has_switch_channel(&channels, device.id);
            let mut message = Vec::new();
            // The switch first: Zigbee2MQTT applies the keys in this order.
            if let Some((key, on)) =
                channels::display_companion(&device, &[&channel.property_name], own_switch)
            {
                message.push((key.to_owned(), Json::text(on)));
            }
            message.push((channel.property_name.clone(), channel_json(value)));
            let publication = Publication {
                topic: set_topic(&self.config.zigbee_base, &device),
                payload: Json::Object(message).compact(),
                switches: moves,
                retained: false,
            };
            self.commit().await?;
            if self.actuator.publish(Link::Devices, publication).await? {
                self.state
                    .controller_values
                    .insert(channel.id, value.clone());
                self.report.sent += 1;
            }
        }
        Ok(())
    }

    async fn emergency(&mut self, zone: &Zone, failure: store::FailureState) -> Step<S> {
        let mut inputs = None;
        let mut stale_state_seconds = 0;
        if failure.emergency {
            let Some(settings) = Self::db(self.store.settings().await)? else {
                return Ok(());
            };
            stale_state_seconds = settings.shadow_interval_seconds.saturating_mul(5).max(300);
            inputs = Some(Self::db(
                self.store.emergency_inputs(zone.id, self.now).await,
            )?);
        }
        for assignment in Self::db(self.store.actuators(zone.id).await)? {
            let device = assignment.device;
            if assignment.thermostat_mode == ThermostatMode::ReadingOnly {
                continue;
            }
            let switch = device.can("switch");
            if !switch && !device.can("thermostat") {
                continue;
            }
            let Some(mut row) =
                Self::db(self.store.emergency_row(assignment.zone_device_id).await)?
            else {
                continue;
            };
            let Some(inputs) = &inputs else {
                if row.armed_episode_id.is_some() {
                    if !switch {
                        self.restore(zone, &device, &mut row).await?;
                    }
                    // The ordinary path must speak again.
                    self.invalidate(device.id);
                    // A dry run keeps the episode open for the one real restore.
                    if !switch && row.restore_attempted_at.is_none() {
                        continue;
                    }
                    reset(&mut row, None);
                    Self::db(self.store.save_emergency_row(&row).await)?;
                }
                continue;
            };
            let fresh = row.armed_episode_id != failure.episode_id;
            if fresh {
                reset(&mut row, failure.episode_id);
            }
            if switch {
                self.emergency_switch(zone, &device, &mut row, inputs, stale_state_seconds)
                    .await?;
            } else {
                self.handover(zone, &device, &mut row, inputs, fresh)
                    .await?;
            }
            Self::db(self.store.save_emergency_row(&row).await)?;
        }
        Ok(())
    }

    #[allow(clippy::too_many_arguments)]
    fn decision(
        &self,
        zone: &Zone,
        device: &Device,
        row: &EmergencyRow,
        action: Action,
        reason_code: String,
        reason: &str,
        profile_version: i64,
    ) -> Decision {
        Decision {
            episode_id: row.armed_episode_id,
            zone_device_id: row.zone_device_id,
            zone_name: zone.name.clone(),
            device_name: device.name.clone(),
            decided_at: self.now,
            action: action.to_string(),
            reason_code,
            reason: reason.to_owned(),
            phase: None,
            phase_deadline_at: None,
            cycle_source: None,
            on_seconds: None,
            off_seconds: None,
            outdoor_c: None,
            profile_version,
        }
    }

    /// One handover until the thermostat is restored, then silence.
    async fn handover(
        &mut self,
        zone: &Zone,
        device: &Device,
        row: &mut EmergencyRow,
        inputs: &EmergencyInputs,
        fresh: bool,
    ) -> Step<S> {
        let capable = rules::handover_capable(device);
        let setpoint = inputs.setpoint_c;
        let plan = plan_thermostat(
            row.handover_attempted_at.is_some(),
            self.now,
            &device.name,
            setpoint,
            capable,
        );
        let decision = self.decision(
            zone,
            device,
            row,
            plan.action,
            plan.reason_code.to_string(),
            &plan.reason,
            inputs.profile_version,
        );
        self.store.record_decision(decision).await;
        if plan.action != Action::Handover {
            if !capable && fresh {
                self.record(
                    zone,
                    device,
                    "handover",
                    "{}".to_owned(),
                    Outcome::NoCommand,
                    None,
                    &plan.reason,
                )
                .await;
            }
            return Ok(());
        }
        let payload = payloads::handover(setpoint).dumps();
        if !self.switching_allowed().await? {
            // Not counted as attempted: the one real attempt still lies ahead.
            self.record(
                zone,
                device,
                "handover",
                payload,
                Outcome::Suppressed,
                None,
                &plan.reason,
            )
            .await;
            return Ok(());
        }
        row.handover_previous_operating_mode = device
            .property(rules::OPERATING_MODE_PROPERTY)
            .and_then(|p| p.last_value_text.clone());
        // Stored and committed before sending: a crash in between counts as attempted.
        row.handover_attempted_at = Some(self.now);
        Self::db(self.store.save_emergency_row(row).await)?;
        self.commit().await?;

        let attempt = if payloads::accepted_setpoint(setpoint) {
            let topic = set_topic(&self.config.zigbee_base, device);
            self.command_mqtt(topic, payload.clone()).await?
        } else {
            Attempt::WITHHELD
        };
        let outcome = attempt.outcome();
        row.handover_result = Some(outcome);
        if attempt.executed {
            row.last_successful_command_state = Some(true);
            row.last_successful_command_at = Some(self.now);
            self.report.sent += 1;
        }
        self.note_outcome(device, outcome).await;
        self.record(
            zone,
            device,
            "handover",
            payload,
            outcome,
            attempt.error,
            &plan.reason,
        )
        .await;
        Ok(())
    }

    /// Puts the operating mode back once, when the episode has ended.
    async fn restore(&mut self, zone: &Zone, device: &Device, row: &mut EmergencyRow) -> Step<S> {
        let plan = plan_restore(
            row.restore_attempted_at.is_some(),
            self.now,
            &device.name,
            row.handover_previous_operating_mode.as_deref(),
        );
        let decision = self.decision(
            zone,
            device,
            row,
            plan.action,
            plan.reason_code.to_string(),
            &plan.reason,
            row.profile_version,
        );
        self.store.record_decision(decision).await;
        let previous = row.handover_previous_operating_mode.clone();
        let (Action::Restore, Some(previous)) = (plan.action, previous) else {
            if plan.restore_attempted_at.is_some() {
                // The earlier mode is unknown: nothing is guessed.
                row.restore_attempted_at = plan.restore_attempted_at;
                row.restore_result = Some(Outcome::NoCommand);
                self.record(
                    zone,
                    device,
                    "restore",
                    "{}".to_owned(),
                    Outcome::NoCommand,
                    None,
                    &plan.reason,
                )
                .await;
            }
            return Ok(());
        };
        let payload = payloads::restore(&previous).dumps();
        if !self.switching_allowed().await? {
            self.record(
                zone,
                device,
                "restore",
                payload,
                Outcome::Suppressed,
                None,
                &plan.reason,
            )
            .await;
            return Ok(());
        }
        row.restore_attempted_at = Some(self.now);
        Self::db(self.store.save_emergency_row(row).await)?;
        self.commit().await?;
        let topic = set_topic(&self.config.zigbee_base, device);
        let attempt = self.command_mqtt(topic, payload.clone()).await?;
        let outcome = attempt.outcome();
        row.restore_result = Some(outcome);
        if attempt.executed {
            self.report.sent += 1;
        }
        self.note_outcome(device, outcome).await;
        self.record(
            zone,
            device,
            "restore",
            payload,
            outcome,
            attempt.error,
            &plan.reason,
        )
        .await;
        Ok(())
    }

    /// The emergency duty cycle of a relay. A phase counts as begun only once it was sent.
    async fn emergency_switch(
        &mut self,
        zone: &Zone,
        device: &Device,
        row: &mut EmergencyRow,
        inputs: &EmergencyInputs,
        stale_state_seconds: i64,
    ) -> Step<S> {
        let prior_state = stored_cycle(row);
        let prior = match prior_state {
            Some(_) => None,
            None => rules::entry_prior_hint(
                Self::db(self.store.last_executed_switch(device.id).await)?,
                self.now,
                inputs.min_on_seconds,
            ),
        };
        let plan = plan_switch(
            prior_state.as_ref(),
            &CycleInput {
                now: self.now,
                profile: inputs.profile.clone(),
                outdoor: inputs.outdoor,
                min_on_seconds: inputs.min_on_seconds,
                min_off_seconds: inputs.min_off_seconds,
                stale_state_seconds,
                prior,
            },
        );
        let heating = plan.action == Action::SwitchOn;
        let new = plan.cycle.state.clone();
        let armed = self.switching_allowed().await?;
        let last = self.state.switch_commands.get(&device.id).copied();
        let mut decision = self.decision(
            zone,
            device,
            row,
            plan.action,
            plan.reason_code.to_string(),
            &plan.reason,
            inputs.profile_version,
        );
        decision.on_seconds = Some(new.on_seconds);
        decision.off_seconds = Some(new.off_seconds);
        decision.outdoor_c = inputs.outdoor.value_c;

        let integration = device.integration.as_str();
        if !rules::WIRED_INTEGRATIONS.contains(&integration) {
            let outcome = unwired(armed);
            self.note_outcome(device, outcome).await;
            decision.phase = row.phase;
            decision.phase_deadline_at = row.phase_deadline_at;
            decision.cycle_source = row.cycle_source;
            self.store.record_decision(decision).await;
            if last != Some((heating, armed, outcome)) {
                self.state
                    .switch_commands
                    .insert(device.id, (heating, armed, outcome));
                self.record(
                    zone,
                    device,
                    "switch",
                    payloads::switch(heating).dumps(),
                    outcome,
                    Some(not_wired(integration, "Schaltbefehle")),
                    &plan.reason,
                )
                .await;
            }
            return Ok(());
        }
        let (payload, attempt) = self.relay(device, heating).await?;
        if integration == "meross" && !attempt.executed && attempt.session_fault {
            self.actuator.invalidate_meross();
        }
        let outcome = attempt.outcome();
        self.note_outcome(device, outcome).await;
        if attempt.executed {
            row.phase = Some(new.phase);
            row.phase_deadline_at = Some(new.phase_deadline);
            row.on_seconds = Some(new.on_seconds);
            row.off_seconds = Some(new.off_seconds);
            row.cycle_source = Some(new.source);
            row.warm_locked = Some(new.warm_locked);
            row.last_successful_command_state = Some(heating);
            row.last_successful_command_at = Some(self.now);
            self.report.sent += 1;
        }
        decision.phase = row.phase;
        decision.phase_deadline_at = row.phase_deadline_at;
        decision.cycle_source = row.cycle_source;
        self.store.record_decision(decision).await;
        if last != Some((heating, armed, outcome)) {
            self.state
                .switch_commands
                .insert(device.id, (heating, armed, outcome));
            self.record(
                zone,
                device,
                "switch",
                payload,
                outcome,
                attempt.error,
                &plan.reason,
            )
            .await;
        }
        Ok(())
    }

    /// On or off for a relay of a wired integration, with the payload for the log.
    async fn relay(&mut self, device: &Device, heating: bool) -> Step<S, (String, Attempt)> {
        self.commit().await?;
        Ok(if device.integration == "zigbee2mqtt" {
            let payload = payloads::switch(heating).dumps();
            let topic = set_topic(&self.config.zigbee_base, device);
            let attempt = self.command_mqtt(topic, payload.clone()).await?;
            (payload, attempt)
        } else {
            let payload = payloads::toggle(TOGGLE_CHANNEL, heating).dumps();
            (
                payload,
                self.command_meross(&device.external_id, heating).await?,
            )
        })
    }

    /// A reading-only valve got nothing while its zone was on the replacement source or in
    /// emergency operation and must get the same room temperature again. Once, on the way
    /// back: the entry is per device, and another zone may still be feeding it.
    async fn feed_again(&mut self, zone: &Zone) -> Step<S> {
        for actuator in Self::db(self.store.actuators(zone.id).await)? {
            if actuator.thermostat_mode == ThermostatMode::ReadingOnly {
                self.state.valve_commands.remove(&actuator.device.id);
            }
        }
        Ok(())
    }

    /// While the zone regulates on its replacement source the valves get no room temperature:
    /// writing one makes the valve's own reading an echo, and thermoctl itself would take the
    /// replacement away.
    async fn valves(&mut self, zone: &Zone, on_replacement: bool) -> Step<S> {
        let armed = self.switching_allowed().await?;
        let actuators = Self::db(self.store.actuators(zone.id).await)?;
        if actuators
            .iter()
            .all(|a| a.thermostat_mode == ThermostatMode::Controlled)
        {
            return Ok(());
        }
        let mut view = Self::db(self.store.zone_view(zone.id, self.now).await)?;
        if on_replacement {
            view.temperature_c = None;
        }
        for command in rules::valve_commands(&actuators, &view) {
            let device = command.device;
            let mut values = Vec::new();
            if let Some(setpoint) = command.setpoint_c {
                values.push((rules::SETPOINT_PROPERTY.to_owned(), Json::number(setpoint)));
            }
            if let Some((property, temperature)) = command.temperature {
                values.push((property.to_owned(), Json::number(temperature)));
            }
            let payload = Json::Object(values).compact();
            let last = self.state.valve_commands.get(&device.id);
            let unchanged = |outcome| last == Some(&(payload.clone(), armed, outcome));
            if armed && unchanged(Outcome::Executed) {
                continue;
            }
            let attempt = if armed {
                let topic = set_topic(&self.config.zigbee_base, device);
                self.command_mqtt(topic, payload.clone()).await?
            } else {
                Attempt::WITHHELD
            };
            let outcome = attempt.outcome();
            self.note_outcome(device, outcome).await;
            let entry = (payload.clone(), armed, outcome);
            if self.state.valve_commands.get(&device.id) == Some(&entry) {
                continue;
            }
            self.state.valve_commands.insert(device.id, entry);
            if attempt.executed {
                self.report.sent += 1;
            }
            self.record(
                zone,
                device,
                "setpoint",
                payload,
                outcome,
                attempt.error,
                &command.reason,
            )
            .await;
        }
        Ok(())
    }

    async fn switches(&mut self, zone: &Zone) -> Step<S> {
        let armed = self.switching_allowed().await?;
        let view = Self::db(self.store.zone_view(zone.id, self.now).await)?;
        let Some((heating, reason)) = view.latest_decision else {
            return Ok(());
        };
        let actuators = Self::db(self.store.actuators(zone.id).await)?;

        for device in rules::switch_devices(&actuators) {
            let probe = Self::db(self.store.probe(zone.id, device.id, self.now).await)?;
            let output = rules::probe_output(probe.as_ref(), heating, &reason, self.now);
            if let Some(id) = output.returning {
                Self::db(self.store.save_probe_return(id, self.now, heating).await)?;
            }
            let last = self.state.switch_commands.get(&device.id).copied();
            let integration = device.integration.as_str();
            if !rules::WIRED_INTEGRATIONS.contains(&integration) {
                let outcome = unwired(armed);
                self.note_outcome(device, outcome).await;
                if last == Some((output.heating, armed, outcome)) {
                    continue;
                }
                self.state
                    .switch_commands
                    .insert(device.id, (output.heating, armed, outcome));
                self.record(
                    zone,
                    device,
                    "switch",
                    payloads::switch(output.heating).dumps(),
                    outcome,
                    Some(not_wired(integration, "Schaltbefehle")),
                    &output.reason,
                )
                .await;
                continue;
            }
            if last == Some((output.heating, armed, Outcome::Executed)) {
                continue;
            }
            let (payload, attempt) = self.relay(device, output.heating).await?;
            let outcome = attempt.outcome();
            if let Some(id) = output.probe_id {
                Self::db(self.store.save_probe_outcome(id, outcome).await)?;
            }
            // Only a refused connection says that the session is stale.
            if integration == "meross" && !attempt.executed && attempt.session_fault {
                self.actuator.invalidate_meross();
            }
            self.note_outcome(device, outcome).await;
            if last == Some((output.heating, armed, outcome)) {
                continue;
            }
            self.state
                .switch_commands
                .insert(device.id, (output.heating, armed, outcome));
            if attempt.executed {
                self.report.sent += 1;
            }
            self.record(
                zone,
                device,
                "switch",
                payload,
                outcome,
                attempt.error,
                &output.reason,
            )
            .await;
        }

        for (device, has_system_mode) in rules::thermostat_devices(&actuators) {
            let last = self.state.switch_commands.get(&device.id).copied();
            let integration = device.integration.as_str();
            if integration != "zigbee2mqtt" {
                let outcome = unwired(armed);
                self.note_outcome(device, outcome).await;
                if last == Some((heating, armed, outcome)) {
                    continue;
                }
                self.state
                    .switch_commands
                    .insert(device.id, (heating, armed, outcome));
                self.record(
                    zone,
                    device,
                    "thermostat",
                    Json::object([("heating", Json::Bool(heating))]).dumps(),
                    outcome,
                    Some(not_wired(integration, "Thermostatbefehle")),
                    &reason,
                )
                .await;
                continue;
            }
            if last == Some((heating, armed, Outcome::Executed)) {
                continue;
            }
            let payload = payloads::thermostat(heating, view.setpoint_c, has_system_mode).dumps();
            self.commit().await?;
            // Out of range is withheld, not failed, as in Python.
            let attempt = if heating && !payloads::accepted_setpoint(view.setpoint_c) {
                Attempt::WITHHELD
            } else {
                let topic = set_topic(&self.config.zigbee_base, device);
                self.command_mqtt(topic, payload.clone()).await?
            };
            let outcome = attempt.outcome();
            self.note_outcome(device, outcome).await;
            if last == Some((heating, armed, outcome)) {
                continue;
            }
            self.state
                .switch_commands
                .insert(device.id, (heating, armed, outcome));
            if attempt.executed {
                self.report.sent += 1;
            }
            self.record(
                zone,
                device,
                "thermostat",
                payload,
                outcome,
                attempt.error,
                &reason,
            )
            .await;
        }
        Ok(())
    }

    async fn matter_config(&mut self) -> bool {
        let prefix = self.config.prefix.trim_matches('/');
        let topic = format!("{prefix}/matter/config");
        if self.store.commit().await.is_err() {
            return false;
        }
        let Ok(payload) = self.store.matter_config().await else {
            return false;
        };
        // Asked in a transaction after reading: a takeover in between is seen.
        if self.store.commit().await.is_err() {
            return false;
        }
        let leads = self.store.is_leader().await;
        // Ended before sending: a slow broker must not hold the lock.
        if self.store.commit().await.is_err() || !matches!(leads, Ok(true)) {
            return false;
        }
        let publication = Publication {
            topic,
            payload,
            switches: false,
            retained: true,
        };
        matches!(
            self.actuator.publish(Link::Primary, publication).await,
            Ok(true)
        )
    }

    async fn all(&mut self) -> Step<S> {
        let zones = Self::db(self.store.zones().await)?;
        let primary = self.actuator.has_primary();
        if primary && let Err(error) = self.primary_state(&zones).await {
            // With the devices elsewhere, a broken Home Assistant broker must not stop
            // the heating.
            if !matches!(error, CycleError::Send(_))
                || self.actuator.external_generation().is_none()
            {
                return Err(error);
            }
        }
        if let (Some(generation), Some(prefix)) = (
            self.actuator.external_generation(),
            self.config.external_device_prefix.clone(),
        ) && generation != self.state.external_generation
        {
            // What was sent before the broker restarted proves nothing any more.
            for device in Self::db(self.store.external_devices(&prefix).await)? {
                self.invalidate(device);
            }
            self.state.external_generation = generation;
        }
        self.controller_channels().await?;

        let failures = Self::db(self.store.failure_states().await)?;
        for zone in &zones {
            if let Some(failure) = failures.get(&zone.id) {
                if failure.emergency || failure.on_replacement {
                    self.state.unfed_zones.insert(zone.id);
                } else if self.state.unfed_zones.contains(&zone.id) {
                    self.feed_again(zone).await?;
                    self.state.unfed_zones.remove(&zone.id);
                }
                self.emergency(zone, *failure).await?;
            }
        }
        // A zone in emergency operation belongs to the path above alone.
        let ordinary: Vec<&Zone> = zones
            .iter()
            .filter(|z| !failures.get(&z.id).is_some_and(|f| f.emergency))
            .collect();
        for zone in &ordinary {
            let on_replacement = failures.get(&zone.id).is_some_and(|f| f.on_replacement);
            self.valves(zone, on_replacement).await?;
        }
        for zone in &ordinary {
            self.switches(zone).await?;
        }
        if primary && self.matter_config().await {
            self.report.sent += 1;
        }
        Ok(())
    }
}

fn unwired(armed: bool) -> Outcome {
    if armed {
        Outcome::Failed
    } else {
        Outcome::Suppressed
    }
}

fn not_wired(integration: &str, what: &str) -> String {
    format!(
        "Anbindung {} ist für {what} in dieser Fassung nicht verdrahtet",
        quoted(integration)
    )
}

fn repr(value: &serde_json::Value) -> String {
    match value {
        serde_json::Value::String(text) => quoted(text),
        other => python_str(other),
    }
}

/// A socket confirms with `SETACK`, and where it names a state, with the one sent.
fn confirmed(answer: &MerossAnswer, on: bool) -> Attempt {
    if answer.method.as_deref() != Some("SETACK") {
        let method = answer
            .method
            .as_deref()
            .map_or_else(|| "None".to_owned(), quoted);
        return Attempt::failed(format!(
            "Geraet bestätigte nicht, sondern antwortete {method}"
        ));
    }
    if let Some((channel, onoff)) = &answer.togglex {
        // Python compares with `==`: `false`, `0` and `0.0` are one value.
        let is = |value: &serde_json::Value, expected: i64| {
            value
                .as_f64()
                .or_else(|| value.as_bool().map(|b| f64::from(u8::from(b))))
                == Some(expected as f64)
        };
        if !is(channel, TOGGLE_CHANNEL) || !is(onoff, on.into()) {
            return Attempt::failed(format!(
                "Geraet bestätigte einen anderen Zustand: Kanal {}, Zustand {}",
                repr(channel),
                repr(onoff)
            ));
        }
    }
    Attempt {
        executed: true,
        ..Attempt::WITHHELD
    }
}

fn stored_cycle(row: &EmergencyRow) -> Option<CycleState> {
    let (phase, deadline) = (row.phase?, row.phase_deadline_at?);
    let (on_seconds, off_seconds) = (row.on_seconds?, row.off_seconds?);
    let seconds = if phase == Phase::On {
        on_seconds
    } else {
        off_seconds
    };
    Some(CycleState {
        phase,
        // The deadline is always the start plus the duration of the phase.
        phase_started_at: deadline
            .checked_sub(SignedDuration::from_secs(seconds))
            .ok()?,
        phase_deadline: deadline,
        source: row.cycle_source?,
        on_seconds,
        off_seconds,
        warm_locked: row.warm_locked?,
    })
}

fn reset(row: &mut EmergencyRow, episode: Option<i64>) {
    *row = EmergencyRow {
        zone_device_id: row.zone_device_id,
        profile_version: row.profile_version,
        armed_episode_id: episode,
        ..EmergencyRow::default()
    };
}

fn channel_json(value: &ChannelValue) -> Json {
    match value {
        ChannelValue::Number(number) => Json::number(*number),
        ChannelValue::Text(text) => Json::text(text),
    }
}

fn has_switch_channel(channels: &[store::WriteChannel], device_id: i64) -> bool {
    channels
        .iter()
        .any(|c| c.device_id == device_id && c.property_name == channels::REMOTE_DISPLAY_SWITCH)
}

/// One publication cycle. `source` is the actor written to the command log.
pub async fn cycle<S: Store, A: Actuator>(
    store: &mut S,
    actuator: &mut A,
    state: &mut PublicationState,
    config: &Config,
    now: Timestamp,
    source: &str,
) -> Result<Report, CycleError<S::Error>> {
    let mut run = Run {
        store,
        actuator,
        state,
        config,
        now,
        source,
        report: Report::default(),
    };
    run.all().await?;
    Ok(run.report)
}

/// The state of one zone, for the immediate answer to a command.
pub async fn send_zone_state<S: Store, A: Actuator>(
    store: &mut S,
    actuator: &mut A,
    config: &Config,
    zone: &Zone,
    now: Timestamp,
) -> Result<usize, CycleError<S::Error>> {
    let modes = store.modes().await.map_err(CycleError::Store)?;
    let mut state = PublicationState::default();
    let mut run = Run {
        store,
        actuator,
        state: &mut state,
        config,
        now,
        source: "system",
        report: Report::default(),
    };
    run.zone_state(zone, &modes).await?;
    Ok(run.report.sent)
}

/// A device with a display has just reported, so it is awake: send what it has not reported
/// back yet, at most once a minute. Never switching.
pub async fn send_display_values_on_report<S: Store, A: Actuator>(
    store: &mut S,
    actuator: &mut A,
    state: &mut PublicationState,
    config: &Config,
    device_id: i64,
    now: Timestamp,
) -> Result<usize, CycleError<S::Error>> {
    let Some(device) = store.device(device_id).await.map_err(CycleError::Store)? else {
        return Ok(0);
    };
    if !channels::may_be_written(&device, None)
        || state
            .display_resent_at
            .get(&device_id)
            .is_some_and(|last| now.duration_since(*last) < DISPLAY_RESEND_MIN_INTERVAL)
    {
        return Ok(0);
    }
    let all = store.write_channels(now).await.map_err(CycleError::Store)?;
    let mut display: Vec<_> = all
        .iter()
        .filter(|c| {
            c.device_id == device_id
                && channels::REMOTE_DISPLAY_PROPERTIES.contains(&c.property_name.as_str())
        })
        .collect();
    display.sort_by(|a, b| a.property_name.cmp(&b.property_name));
    let mut message = Vec::new();
    let mut values = Vec::new();
    for channel in display {
        if channels::write_block(&device, &channel.property_name, &channel.kind, &[]).is_some() {
            continue;
        }
        let Some(value) = &channel.value else {
            continue;
        };
        if channels::echoed(&device, &channel.property_name, value) {
            continue;
        }
        message.push((channel.property_name.clone(), channel_json(value)));
        values.push((channel.id, value.clone()));
    }
    if message.is_empty() {
        return Ok(0);
    }
    let names: Vec<&str> = message.iter().map(|(name, _)| name.as_str()).collect();
    if let Some((key, on)) =
        channels::display_companion(&device, &names, has_switch_channel(&all, device_id))
    {
        message.insert(0, (key.to_owned(), Json::text(on)));
    }
    let publication = Publication {
        topic: set_topic(&config.zigbee_base, &device),
        payload: Json::Object(message).compact(),
        switches: false,
        retained: false,
    };
    store.commit().await.map_err(CycleError::Store)?;
    if !actuator.publish(Link::Devices, publication).await? {
        return Ok(0);
    }
    state.display_resent_at.insert(device_id, now);
    state.controller_values.extend(values);
    Ok(1)
}

/// The two messages of a fault or window notice. They report, they move nothing, and pass the
/// dry run. `window`: the window alarm instead of the sensor fault. Notices of another key are
/// ignored; a failure is returned for the caller to log, never to stop on.
pub async fn send_zone_notice<A: Actuator>(
    actuator: &mut A,
    notice: &Notice,
    prefix: &str,
    window: bool,
) -> Result<(), SendError> {
    let key_prefix = if window { "fenster:" } else { "sensor:" };
    let unusable = |error: TopicError| SendError(error.0);
    let zone_id: i64 = notice
        .key
        .strip_prefix(key_prefix)
        .unwrap_or(&notice.key)
        .parse()
        .map_err(|_| SendError(format!("no zone in notice key {}", quoted(&notice.key))))?;
    let topic = if window {
        topics::window_alarm_topics(zone_id, prefix).map_err(unusable)?
    } else {
        topics::fault_notice_topics(zone_id, prefix).map_err(unusable)?
    };
    let attributes = Json::object([
        ("schluessel", Json::text(&notice.key)),
        ("schwere", Json::text(notice.severity)),
        ("titel", Json::text(&notice.title)),
        ("text", Json::text(&notice.text)),
    ])
    .compact_sorted();
    let state = if notice.severity == "stoerung" {
        "ON"
    } else {
        "OFF"
    };
    for (topic, payload) in [
        (topic.attributes, attributes),
        (topic.state, state.to_owned()),
    ] {
        let publication = Publication {
            topic,
            payload,
            switches: false,
            retained: true,
        };
        actuator.publish(Link::Primary, publication).await?;
    }
    Ok(())
}
