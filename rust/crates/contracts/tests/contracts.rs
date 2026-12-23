use std::cell::Cell;

use serde_json::Value;
use thermoctl_contracts::control::{ControlCore, Decision, Situation, Unported, mismatches};
use thermoctl_contracts::{Contract, case_files, load};

fn decide_contract() -> Contract<Situation, Decision> {
    load("control/decide").unwrap()
}

#[test]
fn every_case_file_loads_with_unique_case_names() {
    let files = case_files();
    for family in [
        "api/",
        "control/",
        "fleet/",
        "matter/",
        "mqtt/",
        "scenarios/",
        "watchdog/",
    ] {
        assert!(
            files.iter().any(|name| name.starts_with(family)),
            "no {family} contracts"
        );
    }
    for name in files {
        let contract: Contract<Value, Value> = load(&name).unwrap();
        assert_eq!(contract.contract, name);
        assert!(!contract.source.is_empty(), "{name}: no source");
        assert!(!contract.cases.is_empty(), "{name}: no cases");
        let mut cases: Vec<_> = contract.cases.iter().map(|case| &case.name).collect();
        cases.sort();
        cases.dedup();
        assert_eq!(
            cases.len(),
            contract.cases.len(),
            "{name}: duplicate case name"
        );
    }
}

#[test]
fn an_unported_core_fails_every_case() {
    let contract = decide_contract();
    assert_eq!(
        mismatches(&Unported, &contract.cases).len(),
        contract.cases.len()
    );
}

/// Answers from the fixture, except for one deliberately wrong case.
struct OneWrong<'a> {
    contract: &'a Contract<Situation, Decision>,
    next: Cell<usize>,
}

impl ControlCore for OneWrong<'_> {
    fn decide(&self, _: &Situation) -> Option<Decision> {
        let index = self.next.replace(self.next.get() + 1);
        let mut decision = self.contract.cases[index].expected.clone();
        decision.heating ^= index == 3;
        Some(decision)
    }
}

#[test]
fn a_single_deviation_is_reported_by_name() {
    let contract = decide_contract();
    let core = OneWrong {
        contract: &contract,
        next: Cell::new(0),
    };
    assert_eq!(
        mismatches(&core, &contract.cases),
        [contract.cases[3].name.as_str()]
    );
}

#[test]
#[ignore = "red until stage 2 ports the control core: cargo test -- --ignored"]
fn rust_control_core_matches_today() {
    let contract = decide_contract();
    let failed = mismatches(&Unported, &contract.cases);
    assert!(
        failed.is_empty(),
        "{} of {} decisions differ, first: {}",
        failed.len(),
        contract.cases.len(),
        failed[0]
    );
}
