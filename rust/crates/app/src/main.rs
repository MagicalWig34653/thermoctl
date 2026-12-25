//! `thermoctl-control [--shadow]`: the control process. Configuration from the same environment
//! variables as the Python service.

use std::process::ExitCode;

use thermoctl_app::config::Config;
use thermoctl_app::log::{self, Level};
use thermoctl_db::{Db, HEAD, SchemaState};

fn refuse(message: &str) -> ExitCode {
    log::write(Level::Error, "thermoctl.app", message, &[]);
    ExitCode::FAILURE
}

#[tokio::main(flavor = "current_thread")]
async fn main() -> ExitCode {
    let mut shadow = false;
    for argument in std::env::args_os().skip(1) {
        if argument == "--shadow" {
            shadow = true;
        } else {
            // Starting to switch because of a mistyped "--shadow" would be the worst outcome.
            return refuse("unknown argument; the only one is --shadow");
        }
    }
    let config = match Config::load() {
        Ok(config) => config,
        Err(error) => return refuse(&error.to_string()),
    };
    log::configure(config.log_level, config.log_format);
    let db = match Db::open(config.database_url.expose()).await {
        Ok(db) => db,
        Err(error) => return refuse(&error.to_string()),
    };
    // The two states `Db::open` accepts but asks the caller to report.
    let unexpected = match db.schema() {
        SchemaState::Current => None,
        SchemaState::Unstamped => {
            Some("the schema was not created by Alembic, its version cannot be compared".to_owned())
        }
        SchemaState::RolledBack { database } => Some(format!(
            "N-1 rollback: code for schema {HEAD} runs on database schema {database}"
        )),
    };
    if let Some(warning) = unexpected {
        log::write(Level::Warning, "thermoctl.db.schema_state", &warning, &[]);
    }
    match thermoctl_app::process::run(db, config, shadow).await {
        Ok(()) => ExitCode::SUCCESS,
        Err(error) => refuse(&format!("cannot start: {error}")),
    }
}
