# Rust port of thermoctl

Python stays in production. Nothing here is part of the image or runs on an installation. Plan and limits:
[docs/konzept-rust.md](../docs/konzept-rust.md).

| Crate | Content | State |
| --- | --- | --- |
| `crates/contracts` | Loads and compares the recorded behaviour in `contracts/`. For tests only. | done |
| `crates/types` | Shared types: `Decimal`, `Timestamp`, stored codes | done |
| `crates/control` | Control rules, replay against the recorded scenarios | stage 2, planned |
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
