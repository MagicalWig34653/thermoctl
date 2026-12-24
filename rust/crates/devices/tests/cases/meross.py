# ruff: noqa: S311 -- seeded random cases, nothing secret
"""Runs the real Meross, forecast and notification code and records what it did.

python meross.py OUT.json [--cases N] [--seed S]
"""

import argparse
import asyncio
import json
import logging
import os
import random
import sys
from datetime import datetime, timedelta
from pathlib import Path
from urllib.error import HTTPError

sys.path.insert(0, str(Path(__file__).resolve().parents[5]))
os.environ.setdefault("THERMOCTL_DATABASE_URL", "sqlite://")
os.environ.setdefault("THERMOCTL_SECRET_KEY", "x" * 40)

from pydantic import SecretStr

from thermoctl.config import get_settings
from thermoctl.integrations import forecast, meross, meross_mqtt, notification
from thermoctl.services import meross_discovery, meross_session

START = datetime(2026, 1, 1)


def t(moment):
    return None if moment is None else moment.isoformat() + "Z"


class Random:
    def __init__(self, r):
        self.r = r

    def choices(self, alphabet, k):
        return [self.r.choice(alphabet) for _ in range(k)]


def text(r):
    return r.choice(["a", "Ä-Schalter", 'q"uote', "back\\slash", "4711", "line\nbreak", "€", "😀"])


def wire(r):
    """Envelope and message exactly as they go out."""
    timestamp = r.randrange(1, 4_000_000_000)
    meross.random = Random(r)
    meross.time = type("T", (), {"time": staticmethod(lambda: timestamp / 1000)})
    payload = {"email": text(r), "n": r.randrange(100), "x": {"y": text(r), "z": None, "b": True}}
    envelope = meross._envelope(payload)
    connection = meross_mqtt.MerossConnection("broker.invalid", text(r), text(r), "0" * 32)
    meross_mqtt.random = Random(r)
    command = {"togglex": {"channel": r.randrange(3), "onoff": r.randrange(2)}}
    message, message_id = meross_mqtt.build_message(
        connection, meross_mqtt.__name__, "SET", command, now=timestamp
    )
    return {
        "payload": payload,
        "nonce": envelope["nonce"],
        "timestamp": envelope["timestamp"],
        "envelope": json.dumps(envelope),
        "user_id": connection.user_id,
        "key": connection.key,
        "password": connection.password,
        "answer_topic": connection.answer_topic,
        "command": command,
        "namespace": meross_mqtt.__name__,
        "message_id": message_id,
        "seconds": timestamp,
        "message": message,
    }


SIGN_INS = [
    "ok",
    "ok",
    "ok",
    "reject:1004",
    "reject:1301",
    "reject:none",
    "network",
    "unreadable",
    "not_object",
    "no_data",
    "no_key",
    "no_broker",
    "status_float",
]
LISTS = ["devices", "devices", "empty", "reject", "network", "unreadable", "not_object", "not_list"]
DEVICES = [
    {
        "uuid": "u1",
        "devName": "Bad",
        "deviceType": "mss710",
        "onlineStatus": 1,
        "channels": [{}, {}],
    },
    {"uuid": "u2", "devName": "Hub", "deviceType": "MSH300", "onlineStatus": 2},
    {"uuid": "", "devName": "no id"},
    {"uuid": "u3"},
    "junk",
    {"uuid": 5, "devName": "x"},
    {"uuid": "u4", "devName": "Ü", "deviceType": None, "onlineStatus": True, "channels": 3},
    {"uuid": "u5", "devName": "y", "deviceType": " Mss425 ", "onlineStatus": 1.0, "channels": []},
]


class Cloud:
    def __init__(self):
        self.script = []
        self.calls = []

    async def post_json(self, url, body, headers):
        login = url.endswith(meross.LOGIN_PATH)
        self.calls.append([url, headers.get("Authorization")])
        kind = self.script[0 if login else 1]
        if kind == "network":
            raise HTTPError(url, 500, "x", None, None)
        if kind == "unreadable":
            raise json.JSONDecodeError("x", "y", 0)
        if kind == "not_object":
            raise meross.MerossError("Meross-Antwort ist kein Objekt")
        if kind.startswith("reject"):
            status = kind.partition(":")[2]
            if status == "none":
                return {"info": "nö"}
            return {"apiStatus": int(status or 1022), **({"info": "Grund"} if status else {})}
        if not login:
            data = {"devices": DEVICES, "empty": [], "not_list": {}}[kind]
            return {"apiStatus": 0, "data": data}
        data = {"token": "tok", "key": "k", "userid": 4711, "mqttDomain": "broker.invalid"}
        if kind == "no_data":
            data = None
        if kind == "no_key":
            del data["key"]
            data["userid"] = ""
        if kind == "no_broker":
            del data["mqttDomain"]
        return {"apiStatus": 0.0 if kind == "status_float" else 0, "data": data}


def account(number):
    base = get_settings()
    email, password = [
        ("a@example.invalid", "one"),
        ("b@example.invalid", "two"),
        (None, "one"),
        ("a@example.invalid", None),
    ][number]
    return base.model_copy(
        update={
            "meross_api_base": "https://cloud.invalid/",
            "meross_email": email,
            "meross_password": None if password is None else SecretStr(password),
        }
    )


def state(cache):
    attempt = cache.last_attempt
    return {
        "connected": cache.connection is not None,
        "http": None if cache.http_session is None else cache.http_session.token,
        "expires_at": t(cache.expires_at),
        "invalid": cache.invalid,
        "retry_after": t(cache.retry_after),
        "next_backoff": int(cache.next_backoff.total_seconds()),
        # Only the cloud's words can match; the network layers name their errors differently.
        "rejection": None
        if cache.last_rejection is None
        else "network"
        if cache.last_rejection.startswith("HTTPError")
        else cache.last_rejection,
        "attempt": None if attempt is None else [t(attempt.at), attempt.outcome],
    }


async def sessions(r):
    cache, cloud = meross_session.MerossSessionCache(), Cloud()
    now, number, steps = START, 0, []
    for _ in range(r.randrange(3, 25)):
        now += timedelta(seconds=r.choice([1, 32, 59, 60, 119, 600, 1800, 3600, 21600]))
        if r.random() < 0.1:
            number = r.randrange(4)
        operation = r.choice(["ensure", "ensure", "fetch", "fetch", "invalidate"])
        cloud.script = [r.choice(SIGN_INS), r.choice(LISTS)]
        cloud.calls = []
        result = None
        try:
            if operation == "ensure":
                result = (
                    await meross_session.ensure_transport(account(number), cloud, cache, now)
                    is not None
                )
            elif operation == "fetch":
                devices = await meross_discovery.fetch_devices(account(number), cloud, cache, now)
                result = (
                    None
                    if devices is None
                    else [
                        [
                            d.uuid,
                            d.name,
                            d.model,
                            d.online,
                            d.channels,
                            meross_discovery._switches(d.model),
                        ]
                        for d in devices
                    ]
                )
            else:
                meross_session.invalidate(cache)
        except ValueError:
            result = "raised"
        steps.append(
            {
                "operation": operation,
                "account": number,
                "script": cloud.script,
                "now": t(now),
                "result": result,
                "calls": cloud.calls,
                "state": state(cache),
            }
        )
    return steps


def weather(r):
    def value():
        return r.choice([None, 0, 7, 12.5, 100, 1e3, "3", "x", True, 0.1, 250.0])

    n = r.randrange(4)
    hourly = {
        "time": [
            r.choice(["2026-01-01T00:00", "2026-06-30T23:00", "bad"])
            if r.random() < 0.1
            else f"2026-01-0{i + 1}T12:00"
            for i in range(n)
        ]
    }
    for name in ("cloud_cover", "shortwave_radiation", "direct_radiation"):
        if r.random() < 0.8:
            hourly[name] = [
                value() if r.random() < 0.2 else r.randrange(900)
                for _ in range(n + (r.random() < 0.05))
            ]
    response = {"hourly": hourly}
    if r.random() < 0.03:
        response = r.choice([[], {}, {"hourly": []}, {"hourly": {"time": "x"}}])
    try:
        parsed = [
            [t(p.time), None if p.direct_radiation_w_m2 is None else str(p.direct_radiation_w_m2)]
            for p in forecast._parse_hourly(response)
        ]
    except Exception:
        parsed = None
    return {"response": response, "parsed": parsed}


def notice(r):
    value = notification.FaultNotice(
        kind="sensor_fault", key=text(r), severity=text(r), title=text(r), text=text(r)
    )
    sent = []

    class Opener:
        def open(self, request, timeout):
            sent.append(request.data.decode())
            raise TimeoutError

    notification._opener = Opener()
    try:
        notification._send_webhook(
            get_settings().model_copy(update={"notify_webhook": "http://hook.invalid"}), value
        )
    except TimeoutError:
        pass
    return {"notice": [value.key, value.severity, value.title, value.text], "body": sent[0]}


def main():
    logging.disable(logging.CRITICAL)
    parser = argparse.ArgumentParser()
    parser.add_argument("out")
    parser.add_argument("--cases", type=int, default=100)
    parser.add_argument("--seed", type=int, default=1)
    args = parser.parse_args()
    r = random.Random(args.seed)

    async def run():
        return [await sessions(r) for _ in range(args.cases)]

    found = {
        "wire": [wire(r) for _ in range(args.cases)],
        "sessions": asyncio.run(run()),
        "weather": [weather(r) for _ in range(args.cases)],
        "notices": [notice(r) for _ in range(args.cases)],
        "reasons": [
            notification._reason(e)
            for e in (
                HTTPError("u", 302, "m", None, None),
                HTTPError("u", 401, "m", None, None),
                TimeoutError(),
                OSError(),
            )
        ],
    }
    Path(args.out).write_text(json.dumps(found) + "\n", encoding="utf-8")
    print(args.cases, "cases of each kind,", sum(map(len, found["sessions"])), "session steps")


if __name__ == "__main__":
    main()
