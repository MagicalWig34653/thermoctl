//! The pure rules against the recorded behaviour of the Python code.

use serde::Deserialize;
use serde::de::DeserializeOwned;
use serde_json::{Value, json};
use thermoctl_contracts::{Contract, load, mismatches};
use thermoctl_control::decision::{Decision, Situation, decide};
use thermoctl_control::emergency::actuator_plan::{plan_restore, plan_switch, plan_thermostat};
use thermoctl_control::emergency::cycle::{CycleInput, CycleState};
use thermoctl_control::pi::{
    ModulatorInput, ModulatorState, PiCycleInput, PiState, pi_cycle, window_modulate,
};
use thermoctl_control::window_drop::{
    temperature_drop_k, temperature_dropped_since, temperature_recovered, window_open_suspected,
};
use thermoctl_types::{Decimal, Timestamp};

fn check<I: DeserializeOwned, E: DeserializeOwned + PartialEq>(name: &str, port: impl Fn(&I) -> E) {
    let contract: Contract<I, E> = load(name).unwrap();
    let failed = mismatches(&contract.cases, port);
    assert!(
        failed.is_empty(),
        "{} of {} differ, first: {}",
        failed.len(),
        contract.cases.len(),
        failed[0]
    );
}

fn parse<T: DeserializeOwned>(value: &Value) -> T {
    T::deserialize(value).unwrap_or_else(|error| panic!("{error}: {value}"))
}

#[test]
fn decisions_match_python() {
    check::<Situation, Decision>("control/decide", decide);
}

#[test]
fn pi_matches_python() {
    check("control/pi", |input: &Value| {
        if input["function"] == "window_modulate" {
            let state: ModulatorState = parse(&input["state"]);
            let input: ModulatorInput = parse(input);
            return json!(window_modulate(&state, &input).unwrap());
        }
        let mut state: PiState = parse(&input["initial_state"]);
        let cycles: Vec<PiCycleInput> = parse(&input["cycles"]);
        let mut outputs = Vec::new();
        for cycle in &cycles {
            let output = pi_cycle(&state, cycle).unwrap();
            state = output.state.clone();
            outputs.push(json!(output));
        }
        json!(outputs)
    });
}

#[derive(Deserialize)]
#[serde(tag = "function")]
enum PlanCall {
    #[serde(rename = "plan_thermostat")]
    Thermostat {
        already_attempted: bool,
        now: Timestamp,
        device_name: String,
        emergency_setpoint_c: Decimal,
        capable: bool,
    },
    #[serde(rename = "plan_restore")]
    Restore {
        already_attempted: bool,
        now: Timestamp,
        device_name: String,
        previous_operating_mode: Option<String>,
    },
    #[serde(rename = "plan_switch")]
    Switch {
        prior_state: Option<CycleState>,
        cycle: CycleInput,
    },
}

#[test]
fn emergency_plans_match_python() {
    check("control/emergency_plan", |call: &PlanCall| match call {
        PlanCall::Thermostat {
            already_attempted,
            now,
            device_name,
            emergency_setpoint_c,
            capable,
        } => json!(plan_thermostat(
            *already_attempted,
            *now,
            device_name,
            *emergency_setpoint_c,
            *capable
        )),
        PlanCall::Restore {
            already_attempted,
            now,
            device_name,
            previous_operating_mode,
        } => json!(plan_restore(
            *already_attempted,
            *now,
            device_name,
            previous_operating_mode.as_deref()
        )),
        PlanCall::Switch { prior_state, cycle } => {
            json!(plan_switch(prior_state.as_ref(), cycle))
        }
    });
}

#[derive(Deserialize)]
struct WindowCase {
    samples: Vec<(Timestamp, Decimal)>,
    now: Timestamp,
    window_minutes: i64,
    opened_at: Timestamp,
    closed_at: Timestamp,
    drop_threshold_k: Decimal,
    max_plausible_drop_k: Decimal,
}

#[test]
fn window_drops_match_python() {
    check("control/window_drop", |case: &WindowCase| {
        let (samples, now, window) = (&case.samples, case.now, case.window_minutes);
        let (threshold, cap) = (case.drop_threshold_k, case.max_plausible_drop_k);
        json!({
            "drop_k": temperature_drop_k(samples, now, window, cap),
            "suspected": window_open_suspected(samples, now, window, threshold, cap),
            "recovered": temperature_recovered(samples, case.opened_at, now, window, threshold),
            "dropped_since_opened":
                temperature_dropped_since(samples, case.closed_at, now, threshold),
        })
    });
}
