"""The MCP server over stdio: Python's and Rust's answers and rows on copies of one database.

    python rust/crates/api/tests/compare/mcp.py --mcp rust/target/debug/examples/mcp [--quick]
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

from run import ODD, TOKENS, ZONE_IDS, Databases, same

READING = {
    "list_zones": {},
    "list_devices": {},
    "read_vacation": {},
    "read_control": {},
    "read_sensor_failure_defaults": {},
    "zone_state": {"zone_id": 1},
    "read_schedule": {"zone_id": 1},
    "read_setpoints": {"zone_id": 1},
    "read_emergency_state": {"zone_id": 2},
    "read_control_parameters": {"zone_id": 1},
    "read_pi_state": {"zone_id": 1},
    "read_sensor_failure_policy": {"zone_id": 2},
    "shadow_decisions": {"zone_id": 1},
    "device_commands": {},
}


class Server:
    def __init__(self, command: list[str], url: str, token: str) -> None:
        environment = dict(
            os.environ,
            THERMOCTL_DATABASE_URL=url,
            THERMOCTL_MCP_TOKEN=token,
            THERMOCTL_SECRET_KEY="compare" * 8,
        )
        self.process = subprocess.Popen(  # noqa: S603
            command,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            env=environment,
        )

    def ask(self, message: dict[str, Any]) -> Any:
        assert self.process.stdin and self.process.stdout
        self.process.stdin.write(json.dumps(message).encode() + b"\n")
        self.process.stdin.flush()
        if "id" not in message:
            return None
        line = self.process.stdout.readline()
        if not line:
            raise RuntimeError(f"no answer to {message}")
        return json.loads(line)

    def stop(self) -> None:
        assert self.process.stdin
        self.process.stdin.close()
        try:
            self.process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            self.process.kill()


def unpacked(answer: Any) -> Any:
    """The text of a result is JSON itself: compared as a value."""
    for item in (answer or {}).get("result", {}).get("content", []):
        if not answer["result"]["isError"]:
            item["text"] = json.loads(item["text"])
    return answer


class Comparison:
    def __init__(self, databases: Databases, binary: Path, token: str | None) -> None:
        self.databases = databases
        plain = databases.tokens.get(token or "", token or "")
        self.servers = [
            Server(
                [sys.executable, "-c", "from thermoctl.mcp.server import main; main()"],
                databases.urls[0],
                plain,
            ),
            Server([str(binary.resolve())], databases.urls[1], plain),
        ]
        self.token = token
        self.number = 0
        self.differences: list[str] = []
        self.send(
            "initialize",
            {
                "protocolVersion": "2025-06-18",
                "capabilities": {},
                "clientInfo": {"name": "compare", "version": "1"},
            },
        )
        for server in self.servers:
            server.ask({"jsonrpc": "2.0", "method": "notifications/initialized"})

    def send(self, method: str, params: Any = None, rows: bool = False) -> None:
        self.number += 1
        message: dict[str, Any] = {"jsonrpc": "2.0", "id": self.number, "method": method}
        if params is not None:
            message["params"] = params
        python, rust = (unpacked(server.ask(message)) for server in self.servers)
        problems = []
        if not same(python, rust):
            problems.append(f"{json.dumps(python)[:900]}\n != {json.dumps(rust)[:900]}")
        if rows:
            left, right = self.databases.snapshot(0), self.databases.snapshot(1)
            problems += [f"table {t}" for t in left if not same(left[t], right[t])]
        if problems:
            label = f"[{self.token}] {method} {json.dumps(params)[:200]}"
            self.differences.append(label + "\n    " + "\n    ".join(problems))

    def call(self, tool: str, arguments: Any, rows: bool = False) -> None:
        self.send("tools/call", {"name": tool, "arguments": arguments}, rows)

    def stop(self) -> None:
        for server in self.servers:
            server.stop()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mcp", type=Path, required=True)
    parser.add_argument("--mariadb")
    parser.add_argument("--quick", action="store_true", help="a few tokens only")
    arguments = parser.parse_args()
    count = 0
    differences: list[str] = []
    with tempfile.TemporaryDirectory(prefix="mcp-compare-") as directory:
        databases = Databases(Path(directory), arguments.mariadb)
        tokens = ["admin", "scoped", "none", "kiosk", "revoked"] if arguments.quick else TOKENS
        for who in tokens:
            # No token at all: neither server starts.
            if not who:
                continue
            databases.reset()
            comparison = Comparison(databases, arguments.mcp, who)
            try:
                for tool, good in READING.items():
                    comparison.call(tool, good, rows=True)
                    if "zone_id" in good:
                        comparison.call(tool, {})
                        for zone in (2, 4, 99):
                            comparison.call(tool, dict(good, zone_id=zone))
                comparison.call("nope", {})
                if who == "admin" or (who == "tenant" and not arguments.quick):
                    every_argument(comparison)
            finally:
                comparison.stop()
            count += comparison.number
            differences += comparison.differences
            print(f"{who}: {len(comparison.differences)} differences", flush=True)
            for difference in comparison.differences[:4]:
                print(difference, flush=True)
    print(f"{count} messages compared, {len(differences)} differences")
    return 1 if differences else 0


def every_argument(comparison: Comparison) -> None:
    send, call = comparison.send, comparison.call
    for method in ("ping", "tools/list", "resources/list", "prompts/list", "nothing/here"):
        send(method)
    send("tools/call", {})
    for version in ("2024-11-05", "2025-11-25", "1999-01-01"):
        send("initialize", {"protocolVersion": version, "capabilities": {},
                            "clientInfo": {"name": "compare", "version": "1"}})
    odd = [*ODD, *ZONE_IDS[:-3], "null", "[1]", "{}", '"1"', "true"]
    for value in odd:
        call("zone_state", {"zone_id": value})
        call("zone_state", {"zone_id": 1, "unknown": value})
        call("shadow_decisions", {"zone_id": 1, "count": value})
        for name in ("zone", "outcome", "from_at", "to_at", "limit"):
            call("device_commands", {name: value})
    for value in (0, 1, 100, 101, -1):
        call("shadow_decisions", {"zone_id": 1, "count": value})
        call("device_commands", {"limit": value})
    for value in ("Bad", "Wohnzimmer „Süd“", "nirgends"):
        call("device_commands", {"zone": value})
    for value in ("2026-01-01", "2026-01-01T00:00:00Z", "2099-01-01T00:00:00+02:00", 0):
        call("device_commands", {"from_at": value})
        call("device_commands", {"to_at": value})
    for value in (10**30, -(10**30), float("inf"), float("-inf"), float("nan")):
        call("device_commands", {"from_at": value})
    call("device_commands", {"from_at": "x", "limit": "y"})
    for tool in ("zone_state", "device_commands"):
        send("tools/call", {"name": tool})


if __name__ == "__main__":
    sys.exit(main())
