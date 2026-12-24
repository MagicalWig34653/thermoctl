//! In CI a database test must not pass by skipping.

mod common;

use std::process::Command;

use common::{REQUIRE, backends, python_interpreter};

#[test]
fn needs_python() {
    let _ = python_interpreter();
}

#[test]
fn needs_mariadb() {
    let _ = backends();
}

#[test]
fn a_missing_database_fails_where_it_is_required() {
    let run = |test: &str, required: bool| {
        let mut command = Command::new(std::env::current_exe().expect("this program"));
        command
            .args([test, "--exact"])
            .env_remove("THERMOCTL_TEST_PYTHON")
            .env_remove("THERMOCTL_TEST_DATABASE_URL")
            .env_remove(REQUIRE);
        if required {
            command.env(REQUIRE, "1");
        }
        command.output().expect("run").status.success()
    };
    for test in ["needs_python", "needs_mariadb"] {
        assert!(run(test, false), "{test}: skipped elsewhere");
        assert!(!run(test, true), "{test}: fails when required");
    }
}
