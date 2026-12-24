//! What to do when a database test lacks Python or MariaDB.

use std::io::Write;

/// Set in CI: there, a test that would be skipped fails.
pub const REQUIRE: &str = "THERMOCTL_TEST_REQUIRE_DATABASES";

/// Printed to the real stderr: the test harness does not capture it.
pub fn skipped(what: &str) {
    assert!(
        std::env::var_os(REQUIRE).is_none_or(|value| value.is_empty()),
        "{what}, and {REQUIRE} is set"
    );
    let _ = writeln!(std::io::stderr(), "SKIPPED: {what}");
}
