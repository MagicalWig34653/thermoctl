//! Loader and checker for the contract fixtures in `contracts/` at the repository root (Rust port, stage 1).
//!
//! The conformance tests live in the crate that ports the behaviour.

use std::fs;
use std::path::{Path, PathBuf};

use serde::Deserialize;
use serde::de::DeserializeOwned;
use serde_json::Value;

pub fn contracts_dir() -> PathBuf {
    Path::new(env!("CARGO_MANIFEST_DIR")).join("../../../contracts")
}

#[derive(Debug, Deserialize)]
pub struct Contract<I, E> {
    pub contract: String,
    pub source: Vec<String>,
    pub cases: Vec<Case<I, E>>,
}

#[derive(Debug, Deserialize)]
pub struct Case<I = Value, E = Value> {
    pub name: String,
    pub input: I,
    pub expected: E,
}

/// Loads one case file, for example `load("control/decide")`.
pub fn load<I: DeserializeOwned, E: DeserializeOwned>(
    name: &str,
) -> Result<Contract<I, E>, String> {
    let path = contracts_dir().join(format!("{name}.json"));
    let text = fs::read_to_string(&path).map_err(|error| format!("{}: {error}", path.display()))?;
    serde_json::from_str(&text).map_err(|error| format!("{}: {error}", path.display()))
}

/// Names of the cases in which `port` answers something else than the recorded behaviour.
pub fn mismatches<I, E: PartialEq>(cases: &[Case<I, E>], port: impl Fn(&I) -> E) -> Vec<&str> {
    cases
        .iter()
        .filter(|case| port(&case.input) != case.expected)
        .map(|case| case.name.as_str())
        .collect()
}

/// Names of all case files. Plain documents (OpenAPI, tool list, schemas) are not case files.
pub fn case_files() -> Vec<String> {
    let root = contracts_dir();
    let mut names = Vec::new();
    for directory in fs::read_dir(&root).expect("contracts directory") {
        let directory = directory.expect("directory entry").path();
        if !directory.is_dir() || directory.ends_with("documents") {
            continue;
        }
        for file in fs::read_dir(&directory).expect("contract family") {
            let file = file.expect("directory entry").path();
            let name = file
                .strip_prefix(&root)
                .expect("below root")
                .with_extension("");
            let name = name.to_string_lossy().into_owned();
            if name != "fleet/protocol_schemas" {
                names.push(name);
            }
        }
    }
    names.sort();
    names
}
