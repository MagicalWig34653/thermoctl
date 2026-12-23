//! The pure rules against the recorded behaviour of the Python code.

use thermoctl_contracts::{Contract, load, mismatches};
use thermoctl_control::decision::{Decision, Situation, decide};

#[test]
fn decisions_match_python() {
    let contract: Contract<Situation, Decision> = load("control/decide").unwrap();
    let failed = mismatches(&contract.cases, decide);
    assert!(
        failed.is_empty(),
        "{} of {} differ, first: {}",
        failed.len(),
        contract.cases.len(),
        failed[0]
    );
}
