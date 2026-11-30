import json
import logging
from pathlib import Path
from threading import Event
from time import monotonic, sleep

import pytest
from sqlalchemy.orm import Session

from tests.helpers import create_zone
from tests.matter_socket import (
    FORMATTED,
    MANUAL,
    QR,
    bridge_status,
    matter_server,
    socket_directory,
)
from thermoctl.config import Settings
from thermoctl.domain.matter_bridge import reset_pairing, status
from thermoctl.domain.zones import matter_zones


def test_matter_off(settings: Settings, session: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("THERMOCTL_MATTER_BRIDGE", "ON")
    monkeypatch.setenv("THERMOCTL_ENTRYPOINT_ADDON", "1")
    monkeypatch.setenv("MATTER_BRIDGE_MATTER_PORT", "6553")
    config = Settings(
        _env_file=None, database_url=settings.database_url, secret_key=settings.secret_key,
    )
    assert config.matter_bridge == "ON"
    result = status(config, session)
    assert result.state == "off" and not result.enabled and result.addon
    assert result.port == 6553
    assert result.mqtt_connected is result.commissioned is result.fabrics is result.window is None
    assert result.zones == [] and result.pairing is None


@pytest.mark.parametrize("online", [True, False])
def test_socket_status_and_zones(
    settings: Settings, session: Session, tmp_path: Path, online: bool,
    caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch,
) -> None:
    caplog.set_level(logging.DEBUG)
    # Der Zonenabgleich gilt nur, wo die Zonen abgeleitet werden (Add-on).
    monkeypatch.setenv("THERMOCTL_ENTRYPOINT_ADDON", "1")
    monkeypatch.delenv("MATTER_BRIDGE_ZONES", raising=False)
    monkeypatch.delenv("MATTER_BRIDGE_CONFIG", raising=False)
    create_zone(session, "bad")
    create_zone(session, "kueche")
    expected = matter_zones(session)
    response = bridge_status(online=online, zones=list(reversed(expected)))
    with socket_directory(tmp_path) as directory:
        config = settings.model_copy(update={
            "matter_bridge": "on", "matter_bridge_storage_dir": directory,
        })
        with matter_server(directory, {"status": response}) as commands:
            result = status(config, session)
            assert result.state == ("running" if online else "starting")
            assert result.enabled and result.port == 6655 and result.mqtt_connected
            assert not result.zones_outdated and result.commissioned is False
            assert result.pairing is not None
            assert result.pairing.qr_payload == QR and result.pairing.manual_code == FORMATTED
            response["zones"] = [{**expected[0], "name": "Alter Name"}, expected[1]]
            assert status(config, session).zones_outdated
            assert commands == ["status", "status"]
    assert all(value not in caplog.text for value in (QR, MANUAL, FORMATTED))


@pytest.mark.parametrize("fallback", ["data", "node", "python"])
def test_storage_directory_lookup(
    settings: Settings, session: Session, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
    fallback: str,
) -> None:
    monkeypatch.delenv("MATTER_BRIDGE_STORAGE_DIR", raising=False)
    monkeypatch.delenv("THERMOCTL_MATTER_BRIDGE_STORAGE_DIR", raising=False)
    monkeypatch.setenv("THERMOCTL_MATTER_BRIDGE", "on")
    with socket_directory(tmp_path) as directory:
        if fallback == "data":
            monkeypatch.setenv("THERMOCTL_DATA_DIR", str(directory))
            monkeypatch.setenv("THERMOCTL_MATTER_BRIDGE_STORAGE_DIR", "")
            directory = directory / "matter-bridge"
            directory.mkdir()
        else:
            monkeypatch.setenv("MATTER_BRIDGE_STORAGE_DIR", str(directory))
            if fallback == "python":
                monkeypatch.setenv("MATTER_BRIDGE_STORAGE_DIR", str(directory / "unused"))
                monkeypatch.setenv("THERMOCTL_MATTER_BRIDGE_STORAGE_DIR", str(directory))
        config = Settings(
            _env_file=None, database_url=settings.database_url, secret_key=settings.secret_key,
        )
        with matter_server(directory, {"status": bridge_status()}):
            assert status(config, session).state == "running"


@pytest.mark.parametrize("reply", [
    f'{{"secret":"{QR} {MANUAL}"\n'.encode(),
    b'{"ok":true,"version":1,"online":"true"}\n',
    b'{"ok":true}\n{"ok":true}\n',
    b'{}',
], ids=["broken-json", "invalid-fields", "multiple-lines", "unterminated"])
def test_bad_reply_is_stopped_or_reports_start_error(
    settings: Settings, session: Session, tmp_path: Path, reply: bytes,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    with socket_directory(tmp_path) as directory:
        config = settings.model_copy(update={
            "matter_bridge": "on", "matter_bridge_storage_dir": directory,
        })
        with matter_server(directory, {"status": reply}):
            assert status(config, session).state == "stopped"
            (tmp_path / "last-error.json").write_text(json.dumps({
                "at": "2026-11-30T10:14:00Z",
                "message": f"Start fehlgeschlagen QR{QR} {MANUAL} {FORMATTED}",
            }))
            result = status(config, session)
            assert result.state == "error" and result.error is not None
            assert result.error.startswith("Start fehlgeschlagen")
            assert result.pairing is None
    for value in (QR, MANUAL, FORMATTED):
        assert value not in result.error and value not in caplog.text


def test_socket_time_limit(settings: Settings, session: Session, tmp_path: Path) -> None:
    release = Event()

    def hang() -> bytes:
        release.wait(5)
        return b""

    with socket_directory(tmp_path) as directory:
        config = settings.model_copy(update={
            "matter_bridge": "on", "matter_bridge_storage_dir": directory,
        })
        with matter_server(directory, {"status": hang}):
            try:
                start = monotonic()
                result = status(config, session)
                assert 1.8 <= monotonic() - start < 3
                assert result.state == "stopped"
            finally:
                release.set()


def test_changes_wait_longer_than_status(
    settings: Settings, session: Session, tmp_path: Path
) -> None:
    """Removing fabrics can take longer than a status read. A reset that finishes after
    3 s must be reported as done, not as an unreachable bridge -- otherwise the page says
    nothing happened while every pairing is already gone."""

    def slow_reset() -> bytes:
        sleep(3)
        return json.dumps(bridge_status()).encode() + b"\n"

    with socket_directory(tmp_path) as directory:
        config = settings.model_copy(update={
            "matter_bridge": "on", "matter_bridge_storage_dir": directory,
        })
        with matter_server(directory, {"reset-pairing": slow_reset}):
            result = reset_pairing(config)
    assert result.commissioned is False


@pytest.mark.parametrize(("addon", "own_zones", "outdated"), [
    ("1", None, True), (None, None, False), ("1", "MATTER_BRIDGE_ZONES", False),
    ("1", "MATTER_BRIDGE_CONFIG", False),
])
def test_zone_hint_only_when_zones_are_derived(
    settings: Settings, session: Session, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
    addon: str | None, own_zones: str | None, outdated: bool,
) -> None:
    """Only the add-on derives the bridge zones from the database at start. With zones
    given by the operator a restart never brings them in line -- no hint then."""
    for name in ("THERMOCTL_ENTRYPOINT_ADDON", "MATTER_BRIDGE_ZONES", "MATTER_BRIDGE_CONFIG"):
        monkeypatch.delenv(name, raising=False)
    if addon:
        monkeypatch.setenv("THERMOCTL_ENTRYPOINT_ADDON", addon)
    if own_zones:
        monkeypatch.setenv(own_zones, "x")
    with socket_directory(tmp_path) as directory:
        config = settings.model_copy(update={
            "matter_bridge": "on", "matter_bridge_storage_dir": directory,
        })
        stale = bridge_status(zones=[{"id": 999, "name": "Alt"}])
        with matter_server(directory, {"status": stale}):
            assert status(config, session).zones_outdated is outdated


def test_start_error_is_shortened(
    settings: Settings, session: Session, tmp_path: Path,
) -> None:
    (tmp_path / "last-error.json").write_text(
        json.dumps({"at": "2026-11-30T10:00:00Z", "message": "x" * 5000})
    )
    config = settings.model_copy(update={
        "matter_bridge": "on", "matter_bridge_storage_dir": tmp_path,
    })
    result = status(config, session)
    assert result.error is not None and len(result.error) <= 500


@pytest.mark.parametrize(
    "entity",
    [
        {"zoneId": 1, "name": "Bad"},
        {"function": "thermostat", "name": "Bad"},
        {"function": "thermostat", "zoneId": "1", "name": "Bad"},
        {"function": "thermostat", "zoneId": True, "name": "Bad"},
        {"function": "Thermostat!", "zoneId": 1, "name": "Bad"},
        {"function": "thermostat", "zoneId": 1, "name": 5},
        "thermostat",
    ],
)
def test_malformed_entities_reject_the_whole_reply(
    settings: Settings, session: Session, tmp_path: Path, entity: object,
) -> None:
    with socket_directory(tmp_path) as directory:
        config = settings.model_copy(update={
            "matter_bridge": "on", "matter_bridge_storage_dir": directory,
        })
        with matter_server(directory, {"status": bridge_status(entities=[entity])}):
            assert status(config, session).state == "stopped"


def test_entities_of_a_new_bridge_and_none_for_an_old_one(
    settings: Settings, session: Session, tmp_path: Path,
) -> None:
    with socket_directory(tmp_path) as directory:
        config = settings.model_copy(update={
            "matter_bridge": "on", "matter_bridge_storage_dir": directory,
        })
        with matter_server(directory, {"status": bridge_status()}):
            assert status(config, session).entities is None
        entity = {"function": "armed", "zoneId": None, "name": "Unscharf"}
        with matter_server(directory, {"status": bridge_status(entities=[entity])}):
            result = status(config, session)
    assert result.entities is not None
    assert [e.model_dump() for e in result.entities] == [
        {"function": "armed", "zone_id": None, "name": "Unscharf"},
    ]


@pytest.mark.parametrize(("size", "expected"), [
    (None, "running"), (1024 * 1024, "running"), (1024 * 1024 + 1, "stopped"),
])
def test_socket_status_accepts_900_entities_within_the_reply_limit(
    settings: Settings, session: Session, tmp_path: Path, size: int | None, expected: str,
) -> None:
    functions = [
        "thermostat", "window_contact", "temperature", "sensor_fault", "boost", "window_alarm",
    ]
    zones = [{"id": zone_id, "name": f"Raum {zone_id}"} for zone_id in range(1, 151)]
    entities = [
        {"function": function, "zoneId": zone["id"], "name": f"{zone['name']} {function}"}
        for zone in zones for function in functions
    ]
    payload = json.dumps(bridge_status(zones=zones, entities=entities)).encode()
    assert len(payload) > 64 * 1024
    reply = (payload if size is None else payload.ljust(size - 1)) + b"\n"
    with socket_directory(tmp_path) as directory:
        config = settings.model_copy(update={
            "matter_bridge": "on", "matter_bridge_storage_dir": directory,
        })
        with matter_server(directory, {"status": reply}):
            result = status(config, session)
    assert result.state == expected
    if expected == "running":
        assert result.entities is not None and len(result.entities) == 900
