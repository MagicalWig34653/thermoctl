use serde_json::Value;
use thermoctl_contracts::{Contract, case_files, load, mismatches};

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
fn a_single_deviation_is_reported_by_name() {
    let contract: Contract<Value, Value> = load("control/decide").unwrap();
    let wrong = &contract.cases[3];
    let failed = mismatches(&contract.cases, |input| {
        let case = contract.cases.iter().find(|case| case.input == *input);
        let mut answer = case.unwrap().expected.clone();
        if *input == wrong.input {
            answer["heating"] = Value::Null;
        }
        answer
    });
    assert_eq!(failed, [wrong.name.as_str()]);
}
