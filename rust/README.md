# Rust port of thermoctl

Python stays in production. Nothing here is part of the image or runs on an installation. Plan and limits:
[docs/konzept-rust.md](../docs/konzept-rust.md).

| Crate | Content | State |
| --- | --- | --- |
| `crates/contracts` | Loads and compares the recorded behaviour in `contracts/`. For tests only. | done |
| `crates/types` | Shared types: `Decimal`, `Timestamp`, stored codes | done |
| `crates/control` | Control rules, replay of the recorded scenarios, `shadow-replay`. Only calculates: no database, network, clock or actuator. | stage 2, done |
| `crates/devices` | Device rules, MQTT, publisher, Meross, forecast, webhook. Run by `crates/app`; checked only against recordings and stand-ins on localhost, never against a device. | stage 3, adapters ported |
| `crates/db` | Database layer: the schema of `migrations/` on SQLite and MariaDB, see below | stage 3, part 1 done |
| `crates/auth` | Permissions, sign-in, tokens, OAuth, passkeys, without an HTTP server, see below | stage 3, part 2 done |
| `crates/app` | The control process `thermoctl-control`, see below. Not part of the image | stage 3, process done |
| … | API, MCP, web data | stage 3, planned |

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

## Permissions and sign-in (`crates/auth`)

Takes the parts of a request (cookie, header, origin, address, fields) and returns a decision; the web and API parts
only translate. `authz` holds the one check, deny by default. `access` and `setup` are what a person may change,
guarded; `administration` holds the rules below them. Audit entries are written here.

The server part has to: pass the client address through `proxy::TrustedProxies` (`FORWARDED_ALLOW_IPS`), limit request
bodies, set cookies and headers as the replies say, call the clean-up functions, and log the setup token once.

Cryptography comes from maintained crates: `argon2` (same parameters and hash text as `argon2-cffi`), `sha2`, `hmac`,
`subtle`, `getrandom`. WebAuthn is `passkey-auth`: pure Rust and it verifies all four algorithms Python offers,
including Ed25519, which `webauthn-rs-core` does not.

The tests drive the real Python application and the Rust functions on equal databases; they need what the database
tests need (below), with `-p thermoctl-auth`.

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

## Device adapters

`thermoctl_devices::publish::cycle` turns the control core's intents into commands through two traits, `Store` and
`Actuator`; what the store has to provide is written at the top of `publish/store.rs`. Nothing is sent unless the
settings row exists, control is armed and the instance leads, asked again before every command; Meross also needs
armed at start-up, a primary broker and a signed-in session.

Each differential test compares a committed sample with what Python did. Large runs (generators in
`crates/devices/tests/cases/`, in a Python environment with the `dev` extra):

```
cd rust
python crates/devices/tests/cases/generate.py /tmp/pure.json --per-kind 30000
python crates/devices/tests/cases/publishing.py /tmp/publishing.json --scenarios 800 --seed 11
python crates/devices/tests/cases/meross.py /tmp/meross.json --cases 5000 --seed 9
DEVICES_CASES=/tmp/pure.json cargo test -p thermoctl-devices --test differential -- --include-ignored
DEVICES_CASES=/tmp/publishing.json cargo test -p thermoctl-devices --test publishing_differential -- --include-ignored
DEVICES_CASES=/tmp/meross.json cargo test -p thermoctl-devices --test meross_differential -- --include-ignored
```

## Control process (`crates/app`)

`thermoctl-control [--shadow]` reads the same environment variables as the Python service and runs ingest, the control
cycle, publication and the loopback health port. It has no web interface, REST or MCP. `--shadow` computes every
interval, opens no broker connection, takes no lead and writes nothing.
It still runs each cycle in a transaction that it rolls back: for the length of one cycle it holds the locks of those
writes (on SQLite the only write lock), and on MariaDB the rolled back inserts use up row numbers. Run it on a copy of
the database, not beside a service that is in charge of a heating system.

`python crates/app/tests/cases/process.py --rust target/debug/thermoctl-control [--url ...]` runs the program against
a scripted broker. Put `TMPDIR` on a fast disk: on a loaded one a cycle can outlast the short test lead.

In the same directory: `bolts.py --rust target/debug/examples/bolts_once` checks the dry-run bolts and a lead lost in
mid-cycle, `edges.py --rust target/debug/examples/cycle_once` repeated presses and overrides, and
`handover.py --rust target/debug/thermoctl-control` Rust, Python, Rust on one database with `kill -9`.

The comparisons run Python and Rust on two copies of one database, with a Python environment that has the project
installed. Without `--url` they use SQLite; with it, two MariaDB databases named after the last path segment.

```
cd rust
cargo build -p thermoctl-app --examples
PYTHONPATH=.. python crates/app/tests/cases/cycle.py --rust target/debug/examples/cycle_once --scenarios 12 \
    [--url mysql+pymysql://root:pruefen@127.0.0.1:3306/thermoctl_app]
PYTHONPATH=.. python crates/app/tests/cases/upkeep.py --rust target/debug/examples/upkeep_once [--url ...]
```

CI runs `process.py`, `bolts.py` and `handover.py` on SQLite (job `differential`); the other scripts and every MariaDB
run are by hand.

Difference to Python: a device number too large for a decimal (SQLite only; MariaDB refuses it) reads as no value.
Python shows it as it came, and fails when it has to average it with a second sensor.
