# ruff: noqa: S311 -- seeded random cases, nothing secret
"""Random cases for the pure rules, answered by the real Python code.

    python tests/cases/generate.py OUT.json [--per-kind N] [--seed S]

`tests/recorded/pure.json` is a small run of it; a large one is read with `DEVICES_CASES`.
"""

import argparse
import json
import os
import random
import sys
from dataclasses import asdict, is_dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[5]))

from pydantic import ValidationError

from thermoctl.domain import device_classes, device_payloads, matter_bridge, zigbee_map

ODD = [None, True, False, 0, 1, 2, 3, 7, -1, 1.0, 2.5, "", " ", "x", "3", [], {}, ["a"]]


def plain(value):
    if is_dataclass(value):
        return {k: plain(v) for k, v in asdict(value).items()}
    if isinstance(value, dict):
        return {k: plain(v) for k, v in value.items()}
    if isinstance(value, frozenset | set):
        return sorted(value)
    if isinstance(value, list | tuple):
        return [plain(v) for v in value]
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, datetime):
        return (value - datetime(1970, 1, 1, tzinfo=UTC)) // timedelta(microseconds=1)
    return value


def maybe(r, obj, key, value, p=0.85):
    if r.random() < p:
        obj[key] = value if r.random() < 0.93 else r.choice(ODD)


PROPERTIES = [
    "state",
    "occupied_heating_setpoint",
    "system_mode",
    "local_temperature",
    "temperature",
    "humidity",
    "battery",
    "linkquality",
    "position",
    "window_open",
    "contact",
    "other",
]
KINDS = ["numeric", "binary", "enum", "text", "switch", "climate", "composite"]


def expose(r, depth):
    entry = {}
    maybe(r, entry, "type", r.choice(KINDS))
    maybe(r, entry, "property", r.choice(PROPERTIES), 0.75)
    maybe(r, entry, "access", r.choice([0, 1, 2, 3, 5, 7]), 0.8)
    maybe(r, entry, "unit", r.choice(["°C", "%"]), 0.3)
    for key in ("value_min", "value_max"):
        maybe(
            r, entry, key, r.choice([0, 5, 30, 4.5, 100, 1e-7, 1e20, "7", "1_000", "no", True]), 0.3
        )
    maybe(
        r,
        entry,
        "values",
        [r.choice(["off", "heat", "ON", 1, 2.5, True, None]) for _ in range(r.randint(0, 3))],
        0.25,
    )
    if depth < 3 and r.random() < 0.35:
        entry["features"] = [expose(r, depth + 1) for _ in range(r.randint(0, 4))]
    return entry


def bridge_list(r):
    devices = []
    for i in range(r.randint(0, 4)):
        device = {}
        maybe(r, device, "friendly_name", r.choice([f"dev{i}", "Coordinator", "bridge"]), 0.95)
        maybe(r, device, "type", r.choice(["Coordinator", "Router", "EndDevice"]))
        maybe(r, device, "ieee_address", f"0x{i:016x}", 0.8)
        definition = {}
        maybe(r, definition, "model", "M1")
        maybe(r, definition, "vendor", "V")
        maybe(r, definition, "exposes", [expose(r, 0) for _ in range(r.randint(0, 4))])
        maybe(r, device, "definition", definition)
        devices.append(device if r.random() < 0.95 else r.choice(ODD))
    return json.dumps(devices if r.random() < 0.95 else r.choice(ODD))


def classes(r):
    payload = bridge_list(r)
    if r.random() < 0.03:
        payload = payload[:-1]
    try:
        found = device_classes.descriptions_from_bridge_list(payload)
    except ValueError as error:
        return payload, {"error": str(error)}
    result = plain(found)
    for device in result:
        device["is_group"] = device.pop("ist_group")
    return payload, {"devices": result}


def payloads(r):
    value = Decimal(r.randint(-100, 700)).scaleb(-r.choice([0, 1, 2]))
    mode = r.choice(["auto", "manual", 'Ärger "q"\n', "off"])
    channel = r.randint(0, 5)
    on, has = r.random() < 0.5, r.random() < 0.5
    given = {"value": str(value), "mode": mode, "channel": channel, "on": on, "has": has}
    restore = json.dumps({"operating_mode": mode})
    handover = json.dumps(
        {
            "operating_mode": "manual",
            "occupied_heating_setpoint": float(device_payloads.quantized_setpoint(value)),
        }
    )
    return given, {
        "quantized": str(device_payloads.quantized_setpoint(value)),
        "switch": json.dumps({"state": "ON" if on else "OFF"}),
        "thermostat": json.dumps(
            device_payloads.thermostat_payload(on, value, has_system_mode=has)
        ),
        "toggle": json.dumps(device_payloads.toggle_payload(channel, on)),
        "handover": handover,
        "restore": restore,
    }


def ieee(r):
    return r.choice(["a", "b", "c", "d", "e", " a ", "", "z"])


def node(r):
    n = {}
    maybe(r, n, "ieeeAddr", ieee(r), 0.95)
    maybe(r, n, "type", r.choice(["Coordinator", "Router", "EndDevice", "Router"]))
    maybe(r, n, "friendlyName", r.choice(["Flur", "  Bad  ", "x" * 200, "\x1c"]), 0.6)
    maybe(r, n, "networkAddress", r.choice([0, 1234, 5.0, 5.5]), 0.5)
    maybe(r, n, "manufacturerName", "Maker", 0.4)
    maybe(r, n, "modelID", "M", 0.4)
    maybe(
        r,
        n,
        "lastSeen",
        r.choice([0, 1_700_000_000_123, -5, 10**15, 253402000000000, -62135596800000]),
        0.5,
    )
    return n


def link(r):
    entry = {}
    for side in ("source", "target"):
        if r.random() < 0.5:
            maybe(r, entry, side, {"ieeeAddr": ieee(r)})
        else:
            maybe(r, entry, side + "IeeeAddr", ieee(r))
    for key in ("linkquality", "lqi"):
        maybe(r, entry, key, r.choice([0, 30, 59, 60, 129, 130, 255, 256, -1, 80.0]), 0.6)
    return entry


def zigbee(r):
    value = {}
    maybe(r, value, "nodes", [node(r) for _ in range(r.randint(0, 7))], 0.97)
    maybe(r, value, "links", [link(r) for _ in range(r.randint(0, 12))], 0.95)
    answer = {"data": {"value": value}, "status": "ok"}
    if r.random() < 0.08:
        answer = {"status": "error"}
        maybe(r, answer, "error", "  routes failed ")
    payload = json.dumps(answer)
    parsed = zigbee_map.parse_response(payload.encode())
    if parsed is None:
        expected = None
    elif isinstance(parsed, zigbee_map.ZigbeeMapError):
        expected = {
            "error": {"message": parsed.message, "source": parsed.source, "code": parsed.code}
        }
    else:
        expected = {"map": plain(parsed)}
    return payload, expected


def reply(r):
    status = {
        "ok": True,
        "version": 1,
        "online": True,
        "mqttConnected": False,
        "port": 5540,
        "zones": [{"id": 1, "name": "Flur"}],
        "commissioned": False,
        "fabrics": [{"index": 1, "label": "l", "vendorId": 5, "vendorName": None}],
        "window": {"open": True, "kind": "initial", "expiresAt": None},
        "pairing": {"qrPairingCode": "MT:ABC", "manualPairingCode": "12345678901"},
        "entities": [{"function": "boost", "zoneId": 1, "name": "Boost"}],
    }
    if r.random() < 0.2:
        status = {"ok": False, "error": r.choice(["unknown_fabric", "Bad", "a" * 65, "x_y", ""])}
    for _ in range(r.choice([0, 1, 1, 2])):
        target = status
        for _ in range(2):
            nested = [v for v in target.values() if isinstance(v, dict)]
            nested += [
                v[0]
                for v in target.values()
                if isinstance(v, list) and v and isinstance(v[0], dict)
            ]
            if nested and r.random() < 0.45:
                target = r.choice(nested)
        if not target:
            continue
        key = r.choice(sorted(target))
        if r.random() < 0.3:
            del target[key]
        else:
            target[key] = r.choice(ODD + ["initial", "other", 1.0, 65536, "MT:", "MT:x\n", "1234"])
    line = json.dumps(status) + "\n"
    try:
        s = matter_bridge.BridgeStatus.model_validate_json(line.encode(), strict=True)
    except ValidationError:
        try:
            failure = matter_bridge._BridgeFailure.model_validate_json(line.encode(), strict=True)
        except ValidationError:
            return line, {"error": "failed_code"}
        return line, {"error": failure.error}
    return line, {
        "online": s.online,
        "mqtt_connected": s.mqtt_connected,
        "port": s.port,
        "zones": [dict(z) if isinstance(z, dict) else z.model_dump() for z in s.zones],
        "commissioned": s.commissioned,
        "fabrics": [f.model_dump() for f in s.fabrics],
        "window": s.window.model_dump(),
        "pairing": None if s.pairing is None else [s.pairing.qr, s.pairing.manual],
        "entities": None if s.entities is None else [e.model_dump() for e in s.entities],
    }


def redact(r):
    pieces = [
        "MT:",
        "mt:",
        "Mt:",
        "1234",
        "567",
        "8901",
        "-",
        " ",
        "1234567",
        "9",
        "a",
        "\n",
        ":",
        "ü",
        "٣",
    ]
    text = "".join(r.choice(pieces) for _ in range(r.randint(0, 14)))
    return text, matter_bridge._redact_pairing(text)


def port(r):
    text = r.choice(
        ["", "0", "1", "5540", "65535", "65536", "000005540", "123456", "-1", " 1", "x", "0000"]
    )
    os.environ["MATTER_BRIDGE_MATTER_PORT"] = text
    return text, matter_bridge._port_from_env()


GENERATORS = [classes, payloads, zigbee, reply, redact, port]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("out")
    parser.add_argument("--per-kind", type=int, default=2000)
    parser.add_argument("--seed", type=int, default=1)
    args = parser.parse_args()
    r = random.Random(args.seed)
    cases = []
    for generator in GENERATORS:
        for _ in range(args.per_kind):
            given, expected = generator(r)
            cases.append({"kind": generator.__name__, "input": given, "expected": expected})
    with open(args.out, "w", encoding="utf-8") as out:
        out.write(
            "[\n"
            + ",\n".join(json.dumps(c, ensure_ascii=True, separators=(",", ":")) for c in cases)
            + "\n]\n"
        )
    print(len(cases), "cases")


if __name__ == "__main__":
    main()
