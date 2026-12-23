"""Records the fleet/agent wire contract by running the real thermoctl-fleet code.

Usage: python -I protocol_contracts.py <fleet source dir> <output dir>
"""

import asyncio
import base64
import inspect
import json
import logging
import sys
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

source_dir, out = Path(sys.argv[1]), Path(sys.argv[2])
sys.path.insert(0, str(source_dir))

import protocol  # noqa: E402
import pydantic  # noqa: E402
from agent import commands_channel as channel  # noqa: E402
from fleet import app as fleet_app  # noqa: E402
from protocol import commands, desired_state, events, maintenance, registration  # noqa: E402
from sse_starlette.sse import ServerSentEvent  # noqa: E402


def write(name, document):
    text = json.dumps(document, indent=2, sort_keys=True, ensure_ascii=False)
    (out / f"{name}.json").write_text(text + "\n", encoding="utf-8")


def write_cases(name, source, cases):
    write(name, {"contract": f"fleet/{name}", "source": source, "cases": cases})


def schemas():
    result = {}
    for module_file in sorted((source_dir / "protocol").glob("*.py")):
        module_name = f"protocol.{module_file.stem}".removesuffix(".__init__")
        module = __import__(module_name, fromlist=["_"])
        for name, value in inspect.getmembers(module, inspect.isclass):
            if value.__module__ == module_name and issubclass(value, pydantic.BaseModel):
                result[f"{module_name}.{name}"] = value.model_json_schema()
    return result


write(
    "protocol_schemas",
    {
        "protocol_version": protocol.PROTOCOL_VERSION,
        "command_types": [item.value for item in commands.CommandType],
        "models": schemas(),
    },
)

# --- what the fleet puts on the command stream --------------------------------

now = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)
digest = "sha256:" + "a" * 64
service = {"image": "registry.example/image", "version": "1.0.0", "digest": digest}
state = desired_state.DesiredState.model_validate(
    {
        "revision": 3,
        "services": {name: service for name in ("thermoctl", "zigbee2mqtt", "mosquitto", "agent")},
        "window": {"from_": "02:00:00", "until": "04:00:00", "not_below_outdoor_temp_c": 5.0},
    }
)
revocation = maintenance.MaintenanceRequest(
    request_id="1" * 32, expires_at=now, revoke_grant_id="2" * 32
)


def command(number, kind, **extra):
    return SimpleNamespace(
        sequence=number,
        command=commands.Command(
            id=f"cmd-{number}", command=kind, expires_at=now, protocol_version=1, **extra
        ),
    )


class Storage:
    def __init__(self, record, queued, pilot):
        self.record, self.queued, self.pilot = record, queued, pilot

    def get_desired_state(self, apartment):
        return self.record

    def get_apartment(self, apartment):
        return SimpleNamespace(pilot_mode=self.pilot)

    def pending_commands(self, apartment, after, at):
        return [item for item in self.queued if item.sequence > after]


async def stream(storage, after, requests):
    fleet_app.pending_maintenance = lambda _storage, _apartment: requests
    polls = 0

    async def disconnected():
        nonlocal polls
        polls += 1
        return polls > 2  # two polls show what is sent once and what is not repeated

    generator = fleet_app._stream_command_events(
        storage, "apartment-1", after, 0, fleet_app.COMMANDS_SSE_RETRY_MS, disconnected, "abc123"
    )
    return [event async for event in generator]


record = SimpleNamespace(revision=3, state_json=state.model_dump_json())
all_commands = [
    command(n, kind, **({"lines": 50} if kind == "fetch_logs" else {}))
    for n, kind in enumerate(commands.CommandType, start=1)
]
cases = []
for name, storage, after, requests in [
    ("nothing_pending", Storage(None, [], False), 0, []),
    ("every_command_type", Storage(None, all_commands, False), 0, []),
    ("resume_after_sequence_3", Storage(None, all_commands, False), 3, []),
    ("desired_state_pilot", Storage(record, [], True), 7, []),
    ("maintenance_revocation", Storage(None, [], False), 0, [revocation]),
    (
        "order_desired_maintenance_command",
        Storage(record, all_commands[:1], False),
        0,
        [revocation],
    ),
]:
    sent = asyncio.run(stream(storage, after, requests))
    cases.append(
        {
            "name": name,
            "input": {
                "after_sequence": after,
                "epoch": "abc123",
                "pilot_mode": storage.pilot,
                "desired_state": json.loads(storage.record.state_json) if storage.record else None,
                "maintenance": [json.loads(item.model_dump_json()) for item in requests],
                "queued": [
                    {
                        "sequence": item.sequence,
                        "command": json.loads(item.command.model_dump_json()),
                    }
                    for item in storage.queued
                ],
            },
            "expected": {
                "events": sent,
                "wire": [ServerSentEvent(**event).encode().decode() for event in sent],
            },
        }
    )
write_cases("command_stream", ["thermoctl-fleet/fleet/app.py"], cases)

# --- what the agent accepts from the stream -----------------------------------

logging.disable(logging.CRITICAL)
valid = {
    "id": "cmd-1",
    "command": "report_now",
    "expires_at": "2026-01-01T12:00:00Z",
    "protocol_version": 1,
}
without = {key: value for key, value in valid.items() if key != "protocol_version"}
inputs = [
    ("valid", "message", valid),
    ("valid_fetch_logs", "message", valid | {"command": "fetch_logs", "lines": 500}),
    ("extra_field_ignored", "message", valid | {"extra": 1}),
    ("lines_zero", "message", valid | {"command": "fetch_logs", "lines": 0}),
    ("lines_too_many", "message", valid | {"command": "fetch_logs", "lines": 501}),
    ("unknown_command", "message", valid | {"command": "factory_reset"}),
    (
        "newer_protocol_version",
        "message",
        valid | {"protocol_version": protocol.PROTOCOL_VERSION + 1},
    ),
    ("missing_protocol_version", "message", without),
    ("empty_id", "message", valid | {"id": ""}),
    ("not_json", "message", "{"),
    (
        "desired_state_valid",
        "desired_state",
        {"desired_state": json.loads(state.model_dump_json()), "pilot_mode": False},
    ),
    ("desired_state_incomplete", "desired_state", {"pilot_mode": True}),
    ("maintenance_revocation", "maintenance", json.loads(revocation.model_dump_json())),
    (
        "maintenance_extra_field",
        "maintenance",
        json.loads(revocation.model_dump_json()) | {"extra": 1},
    ),
]
parsers = {
    "message": channel._parse_event_data,
    "desired_state": channel._parse_desired_state_event,
    "maintenance": channel._parse_maintenance_event,
}
cases = []
for name, event, data in inputs:
    raw = data if isinstance(data, str) else json.dumps(data)
    item = parsers[event](raw)
    if item is None:
        expected = {"kind": "ignored"}
    elif isinstance(item, channel.RejectedCommand):
        # Only the id: the reason embeds the validation library's own wording.
        expected = {"kind": "rejected", "id": item.id}
    elif isinstance(item, commands.Command):
        expected = {"kind": "command", "value": json.loads(item.model_dump_json())}
    else:
        value = item.event if event == "desired_state" else item.request
        expected = {"kind": event, "value": json.loads(value.model_dump_json())}
    cases.append({"name": name, "input": {"event": event, "data": raw}, "expected": expected})
write_cases("agent_event_parsing", ["thermoctl-fleet/agent/commands_channel.py"], cases)

# --- shared pure functions ----------------------------------------------------

cases = []
for key in [
    "zigbee2mqtt:bridge",
    "tenant-report:1",
    "fenster:2",
    "schaltbefehl:3",
    "sensor:4",
    "unknown:5",
    "FENSTER:6",
    "fenster",
]:
    event = events.Event(schluessel=key, schwere="stoerung", titel="title", text="text")
    cases.append(
        {
            "name": key,
            "input": {"event": event.model_dump(), "received": "2026-01-01T12:00:00Z"},
            "expected": json.loads(events.fault_event_from_event(event, now).model_dump_json()),
        }
    )
write_cases("fault_events", ["thermoctl-fleet/protocol/events.py"], cases)

cases = []
for name, raw in [("zeros", bytes(32)), ("ones", b"\xff" * 32), ("counting", bytes(range(32)))]:
    key = base64.b64encode(raw).decode()
    cases.append(
        {
            "name": name,
            "input": {"public_key": key},
            "expected": registration.verification_code_for(key),
        }
    )
write_cases("verification_code", ["thermoctl-fleet/protocol/registration.py"], cases)
