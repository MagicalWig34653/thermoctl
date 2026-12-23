# Rust port of thermoctl

Python stays in production. Nothing here is part of the image or runs on an installation. Plan and limits:
[docs/konzept-rust.md](../docs/konzept-rust.md).

| Crate | Content | State |
| --- | --- | --- |
| `crates/contracts` | Loads and compares the recorded behaviour in `contracts/`. For tests only. | done |
| `crates/types` | Shared types: `Decimal`, `Timestamp`, stored codes | done |
| `crates/control` | Control rules, replay of the recorded scenarios, `shadow-replay`. Only calculates: no database, network, clock or actuator. | stage 2, done |
| `crates/db`, `crates/app`, … | Database layer, API, MCP, device adapters, permissions | stage 3, planned |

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
