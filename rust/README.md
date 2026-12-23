# Rust port of thermoctl

Python stays in production. Nothing here is part of the image or runs on an installation. Plan and limits:
[docs/konzept-rust.md](../docs/konzept-rust.md).

| Crate | Content | State |
| --- | --- | --- |
| `crates/contracts` | Loads and compares the recorded behaviour in `contracts/`. For tests only. | done |
| `crates/types` | Shared types: `Decimal`, `Timestamp`, stored codes | done |
| `crates/control` | Control rules, replay of the recorded scenarios, `shadow-replay`. Only calculates: no database, network, clock or actuator. | stage 2, done |
| `crates/db` | Database layer: the schema of `migrations/` on SQLite and MariaDB, see below | stage 3, part 1 done |
| `crates/app`, … | API, MCP, device adapters, permissions | stage 3, planned |

- One session owns one crate. A new crate is a new folder; the workspace picks up `crates/*` by itself.
- `types` is shared by all: a change there is its own small commit. It holds only what two crates need.
- Versions of dependencies are in `[workspace.dependencies]`. On a conflict in `Cargo.lock`, take one side and run
  `cargo check`.
- Fleet server, gateway agent and watchdog are in `rust/` of the repository thermoctl-fleet. The two repositories share
  recorded contracts, no crate: device and cloud ship separately.

`Decimal` calculates like Python's `decimal` (28 significant digits, half-even, trailing zeros kept), because stored
values and texts depend on it. Proof: `contracts/control/decimal.json`.

```
cargo fmt --check
cargo clippy --locked --all-targets -- -D warnings
cargo test --locked
```

## Database layer (`crates/db`)

`Db::open(THERMOCTL_DATABASE_URL)` connects like `thermoctl/db/engine.py` and refuses a schema like
`schema_state.py`. Rust runs no migration: Alembic alone changes the schema. On a new migration, change the row types
in `crates/db/src/models/` and `HEAD` in `schema.rs`; the tests compare both with `contracts/documents/db_schema.json`.
Writes the database has to decide are in `rules` (table in the crate documentation).

The cross tests run the real Python models beside the Rust ones. They need an interpreter with the project installed,
and a MariaDB server for the second database; without them they print `SKIPPED` and check less. CI sets
`THERMOCTL_TEST_REQUIRE_DATABASES=1`, which turns a skip into a failure.

```
THERMOCTL_TEST_PYTHON=/path/to/venv/bin/python \
THERMOCTL_TEST_DATABASE_URL=mysql+pymysql://root:pruefen@127.0.0.1:3306/thermoctl_test \
cargo test -p thermoctl-db
```

## Control core

`thermoctl_control::step(configuration, state, event, now)` returns the next state and what was decided. Python stays
the reference and the only writer to actuators.

`shadow-replay [FILE]` reads events as JSON lines (or from standard input) and writes one JSON line per event that
decided something. The first line is a `configuration`; the format is described in the program, an example is
`crates/control/tests/recorded/events.jsonl`.

```
cargo run --release --bin shadow-replay -- crates/control/tests/recorded/events.jsonl
```

CI compares random situations of two fixed seeds. After a change to the rules, in Python or in Rust, compare
thousands more (about a minute). The first
command runs in the repository root in the Python environment with the `dev` extra:

```
python tools/contracts/random_cases.py /tmp/cases --runs 36 --jobs 8 --scale 0.5 --seed 7
cd rust && CONTROL_CASES=/tmp/cases cargo test --release -p thermoctl-control --test differential -- --ignored --nocapture
```
