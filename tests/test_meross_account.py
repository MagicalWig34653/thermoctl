"""Meross-Konto (Adresse, E-Mail, Passwort) aus der Oberfläche (Karte 53DB05D4).

Die Wolke ist eine Attrappe des `JsonTransport`; alles davor ist der echte Weg.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
from base64 import b64decode
from collections.abc import Callable, Mapping
from datetime import timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, text
from sqlalchemy.orm import Session, sessionmaker

from tests.helpers import create_settings, source
from tests.test_ui_api_operations import _call, _fehler
from thermoctl.config import Settings, get_settings
from thermoctl.db.base import utcnow
from thermoctl.db.engine import create_engine_from_settings
from thermoctl.db.models.device import Device
from thermoctl.db.models.lookup import Integration
from thermoctl.db.models.operations import AuditEvent, Setting
from thermoctl.domain.meross_account import with_account
from thermoctl.domain.time import utc_iso
from thermoctl.services import shadow_loop
from thermoctl.services.meross_discovery import fetch_devices
from thermoctl.services.meross_refresh import _run_detached_meross_refresh
from thermoctl.services.meross_session import MerossSessionCache, adopt_account, ensure_transport

Als = Callable[[list[tuple[str, int | None]]], TestClient]

RECHTE: list[tuple[str, int | None]] = [("setting.manage", None), ("zone.read", None)]
ROUTE = "/ui-api/settings/meross"
STANDARD = "https://iotx-eu.meross.com"
NEU = {"email": "neu@example.org", "password": "geheim-passwort-1"}


class Wolke:
    """Merkt sich, wohin mit welchem Konto angemeldet wurde."""

    def __init__(self) -> None:
        self.logins: list[tuple[str, str, str]] = []

    async def post_json(
        self, url: str, body: Mapping[str, object], headers: Mapping[str, str]
    ) -> Mapping[str, object]:
        if url.endswith("/signIn"):
            sent = json.loads(b64decode(str(body["params"])))
            self.logins.append((url.split("/v1/")[0], sent["email"], sent["password"]))
            if sent["password"] == _md5("incorrect"):
                return {"apiStatus": 1004, "info": "sensitive cloud detail"}
            return {"apiStatus": 0, "data": {"token": "t", "key": "k", "userid": "1",
                                             "mqttDomain": "mqtt-eu.meross.com"}}
        return {"apiStatus": 0, "data": [{"uuid": "u1", "devName": "Steckdose Bad"}]}


def _md5(text: str) -> str:
    return hashlib.md5(text.encode()).hexdigest()  # noqa: S324


@pytest.fixture(autouse=True)
def ohne_umgebung(monkeypatch: pytest.MonkeyPatch) -> Any:
    for name in ("EMAIL", "PASSWORD", "API_BASE"):
        monkeypatch.delenv(f"THERMOCTL_MEROSS_{name}", raising=False)
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.fixture
def anlage(session: Session) -> None:
    source(session, "web")
    create_settings(session)
    session.add(Integration(code="meross", label="Meross"))
    session.commit()


def _effektiv(session: Session) -> Settings:
    session.expire_all()
    return with_account(session, get_settings())


@pytest.mark.parametrize("method", ["GET", "PUT", "DELETE"])
def test_without_the_right_nothing_works(
    client_als: Als, session: Session, anlage: None, method: str
) -> None:
    client = client_als([("zone.read", None)])

    response = _call(client, method, ROUTE, NEU if method == "PUT" else None)

    assert response.status_code == 403, response.text
    assert _effektiv(session).meross_email is None


def test_saved_account_reaches_the_reconciliation_and_no_password_comes_back(
    client_als: Als, session: Session, anlage: None
) -> None:
    client = client_als(RECHTE)
    wolke = Wolke()
    client.app.state.session_factory = sessionmaker(session.get_bind())  # type: ignore[attr-defined]
    client.app.state.meross_transport = wolke  # type: ignore[attr-defined]
    client.app.state.meross_session_cache = MerossSessionCache()  # type: ignore[attr-defined]

    saved = _call(client, "PUT", ROUTE, NEU)
    assert saved.status_code == 200, saved.text
    assert saved.json() == {
        "email": "neu@example.org",
        "api_base": STANDARD,
        "password_configured": True,
        "source": None,
    }
    asyncio.run(_run_detached_meross_refresh(client.app, utcnow()))  # type: ignore[arg-type]

    assert wolke.logins[-1] == (STANDARD, "neu@example.org", _md5("geheim-passwort-1"))
    session.expire_all()
    assert [d.display_name for d in session.scalars(select(Device))] == ["Steckdose Bad"]
    antworten = [
        saved,
        client.get(ROUTE),
        client.get("/ui-api/settings"),
        client.get("/ui-api/interfaces"),
    ]
    assert all(a.status_code == 200 for a in antworten)
    audit = session.scalars(select(AuditEvent)).all()
    protokoll = " ".join(f"{e.action} {e.summary} {e.detail}" for e in audit)
    assert "Meross-Konto gespeichert" in protokoll
    for inhalt in [*(a.text for a in antworten), protokoll]:
        assert "geheim-passwort" not in inhalt
        assert _md5("geheim-passwort-1") not in inhalt
    meross = next(
        i for i in antworten[-1].json()["interfaces"] if i["key"] == "meross"
    )
    assert [(d["name"], d["value"], d["source"]) for d in meross["details"]] == [
        ("Konto", "neu@example.org", "Datenbank"),
        ("Passwort", "hinterlegt", "Datenbank"),
        ("Adresse", STANDARD, "Datenbank"),
    ]


def test_only_the_current_accounts_last_attempt_counts(
    client_als: Als, session: Session, anlage: None
) -> None:
    client = client_als(RECHTE)
    app = client.app
    app.state.shadow_loop_running = True  # type: ignore[attr-defined]
    app.state.session_factory = sessionmaker(session.get_bind())  # type: ignore[attr-defined]
    app.state.meross_transport = Wolke()  # type: ignore[attr-defined]
    app.state.meross_session_cache = MerossSessionCache()  # type: ignore[attr-defined]

    def tile() -> dict[str, Any]:
        response = client.get("/ui-api/interfaces")
        assert "sensitive cloud detail" not in response.text
        assert "incorrect" not in response.text
        return next(i for i in response.json()["interfaces"] if i["key"] == "meross")

    for password, state in [("incorrect", "error"), ("correct", "running"), ("incorrect", "error")]:
        assert _call(client, "PUT", ROUTE, {**NEU, "password": password}).status_code == 200
        assert tile()["state"] == "starting"
        assert tile()["last_attempt_at"] is None
        now = utcnow()
        asyncio.run(_run_detached_meross_refresh(app, now))  # type: ignore[arg-type]
        result = tile()
        assert result["state"] == state
        assert result["last_attempt_at"] == utc_iso(now)
        if state == "error":
            assert "Meross hat die Anmeldung abgelehnt" in result["finding"]
            assert "E-Mail und Passwort" in result["finding"]
    assert session.scalar(select(Device)) is not None
    assert _call(client, "DELETE", ROUTE).status_code == 200
    assert tile()["state"] == "off"
    assert tile()["last_attempt_at"] is None


def test_a_changed_account_drops_the_cached_session_and_backoff(anlage: None) -> None:
    cache = MerossSessionCache()
    wolke = Wolke()
    now = utcnow()
    alt = Settings(meross_email="a@example.org", meross_password="eins")  # type: ignore[arg-type]
    neu = Settings(meross_email="a@example.org", meross_password="zwei")  # type: ignore[arg-type]

    async def lauf() -> None:
        assert await ensure_transport(alt, wolke, cache, now) is not None
        assert await ensure_transport(alt, wolke, cache, now) is not None
        assert len(wolke.logins) == 1
        cache.retry_after = now + timedelta(minutes=30)
        assert await ensure_transport(neu, wolke, cache, now) is not None

    asyncio.run(lauf())
    assert [password for _, _, password in wolke.logins] == [_md5("eins"), _md5("zwei")]


def test_change_delete_and_environment_as_start_value(
    client_als: Als, session: Session, anlage: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("THERMOCTL_MEROSS_EMAIL", "env@example.org")
    monkeypatch.setenv("THERMOCTL_MEROSS_PASSWORD", "env-passwort")
    get_settings.cache_clear()
    client = client_als(RECHTE)
    assert client.get(ROUTE).json()["source"] == "umgebung"

    # nur das Passwort, dann nur die E-Mail: der Rest bleibt
    _call(client, "PUT", ROUTE, {"password": "neu"})
    changed = _call(client, "PUT", ROUTE, {"email": "zwei@example.org"}).json()
    assert changed["source"] == "oberflaeche"
    effektiv = _effektiv(session)
    assert effektiv.meross_email == "zwei@example.org"
    assert effektiv.meross_password is not None
    assert effektiv.meross_password.get_secret_value() == "neu"

    other = {"api_base": "https://iotx-us.meross.com", "password": "us"}
    assert _call(client, "PUT", ROUTE, other).status_code == 200
    assert _effektiv(session).meross_api_base == "https://iotx-us.meross.com"

    deleted = _call(client, "DELETE", ROUTE)
    assert deleted.status_code == 200, deleted.text
    assert deleted.json() == {
        "email": None,
        "api_base": STANDARD,
        "password_configured": False,
        "source": "oberflaeche",
    }
    # Gelöscht bleibt gelöscht, auch wenn der Server noch eine Vorgabe hat.
    effektiv = _effektiv(session)
    assert effektiv.meross_email is None and effektiv.meross_password is None


@pytest.mark.parametrize(
    ("body", "field"),
    [
        ({}, "email"),
        ({"email": "kein-at", "password": "x"}, "email"),
        ({"email": "a@example.org"}, "password"),
        ({"password": "x"}, "email"),
        ({"email": "a@example.org", "password": ""}, "password"),
        ({**NEU, "api_base": "http://iotx-eu.meross.com"}, "api_base"),
        ({**NEU, "api_base": "https://user:geheim@meross.com"}, "api_base"),
        ({**NEU, "api_base": "meross.com"}, "api_base"),
        ({**NEU, "api_base": "https://meross.com:99999"}, "api_base"),
    ],
)
def test_invalid_input_is_rejected_without_quoting_it(
    client_als: Als, session: Session, anlage: None, body: dict[str, str], field: str
) -> None:
    response = _call(client_als(RECHTE), "PUT", ROUTE, body)

    _fehler(response, 422, "validation", field)
    assert "geheim" not in response.text
    assert _effektiv(session).meross_email is None


def test_the_password_never_follows_to_a_new_address(
    client_als: Als, session: Session, anlage: None
) -> None:
    client = client_als(RECHTE)
    _call(client, "PUT", ROUTE, NEU)

    response = _call(client, "PUT", ROUTE, {"api_base": "https://anderswo.example.org"})

    _fehler(response, 422, "validation", "password")
    assert _effektiv(session).meross_api_base == STANDARD


def test_the_running_loop_reconciles_right_after_a_change(
    client_als: Als, session: Session, anlage: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = client_als(RECHTE)
    app = client.app
    app.state.session_factory = sessionmaker(session.get_bind())  # type: ignore[attr-defined]
    app.state.meross_transport = Wolke()  # type: ignore[attr-defined]
    app.state.meross_session_cache = MerossSessionCache()  # type: ignore[attr-defined]
    accounts: list[str | None] = []
    monkeypatch.setattr(
        shadow_loop,
        "_start_meross_refresh",
        lambda app, now: accounts.append(_effektiv(session).meross_email),
    )

    calls = 0
    seen_before_change: list[str | None] = []

    async def interval(_factory: object) -> float:
        # Called at the start of a pass, when the loop has no database work in
        # flight. Test and loop share one connection, so writing at any other
        # moment races the worker thread (on MariaDB: a lost pass, InterfaceError).
        nonlocal calls
        calls += 1
        if calls == 5:
            seen_before_change.extend(accounts)
            row = session.get(Setting, 1)
            assert row is not None
            row.meross_email, row.meross_password = "neu@example.org", "x"
            session.commit()
        return 0.01

    monkeypatch.setattr(shadow_loop, "_shadow_interval_s", interval)

    async def wait_for_accounts(count: int) -> None:
        for _ in range(500):
            if len(accounts) >= count:
                return
            await asyncio.sleep(0.01)
        raise AssertionError(f"only {accounts}")

    async def run() -> None:
        task = asyncio.create_task(shadow_loop._shadow_loop(app))  # type: ignore[arg-type]
        try:
            await wait_for_accounts(2)
        finally:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task

    asyncio.run(run())
    # Four passes without a change reconciled once, the change right away.
    assert seen_before_change == [None]
    assert accounts == [None, "neu@example.org"]


def test_an_account_from_the_interface_starts_the_loop_after_a_restart(
    session: Session, anlage: None
) -> None:
    row = session.get(Setting, 1)
    assert row is not None
    row.meross_email, row.meross_password = "neu@example.org", "x"
    session.commit()

    assert not shadow_loop._shadow_loop_needed(get_settings())
    assert shadow_loop._shadow_loop_needed(_effektiv(session))


def test_a_saved_password_stays_with_the_address_it_was_saved_for(
    client_als: Als, session: Session, anlage: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    _call(client_als(RECHTE), "PUT", ROUTE, NEU)

    monkeypatch.setenv("THERMOCTL_MEROSS_API_BASE", "https://anderswo.example.org")
    get_settings.cache_clear()

    assert _effektiv(session).meross_api_base == STANDARD


def test_sql_errors_never_carry_the_values(settings: Settings) -> None:
    engine = create_engine_from_settings(settings)
    with pytest.raises(Exception) as error, engine.connect() as connection:  # noqa: PT011
        connection.execute(text("SELECT * FROM fehlt WHERE x = :x"), {"x": "geheim-passwort"})
    assert "geheim-passwort" not in str(error.value)
    engine.dispose()


@pytest.mark.parametrize("outcome", ["ok", "rejected", "offline"])
def test_a_sign_in_overtaken_by_a_new_account_leaves_no_trace(outcome: str) -> None:
    cache = MerossSessionCache()
    now = utcnow()
    alt = Settings(meross_email="a@example.org", meross_password="eins")  # type: ignore[arg-type]
    neu = Settings(meross_email="b@example.org", meross_password="zwei")  # type: ignore[arg-type]

    class Ueberholt(Wolke):
        async def post_json(
            self, url: str, body: Mapping[str, object], headers: Mapping[str, str]
        ) -> Mapping[str, object]:
            adopt_account(cache, neu)  # jemand speichert, während die Anmeldung läuft
            if outcome == "offline":
                raise OSError("Netz weg")
            if outcome == "rejected":
                return {"apiStatus": 1004, "info": "falsches Passwort"}
            return await super().post_json(url, body, headers)

    async def lauf() -> None:
        assert await ensure_transport(alt, Ueberholt(), cache, now) is None
        cache.account = None
        assert await fetch_devices(alt, Ueberholt(), cache, now) is None

    asyncio.run(lauf())
    assert cache.http_session is None and cache.retry_after is None
    assert cache.last_attempt is None


def test_a_late_device_list_cannot_confirm_a_replacement_account() -> None:
    cache = MerossSessionCache()
    old = Settings(meross_email="a@example.org", meross_password="old")  # type: ignore[arg-type]
    new = Settings(meross_email="b@example.org", meross_password="new")  # type: ignore[arg-type]

    class DelayedList(Wolke):
        async def post_json(
            self, url: str, body: Mapping[str, object], headers: Mapping[str, str]
        ) -> Mapping[str, object]:
            if not url.endswith("/signIn"):
                adopt_account(cache, new)
            return await super().post_json(url, body, headers)

    assert asyncio.run(fetch_devices(old, DelayedList(), cache, utcnow())) is None
    assert cache.attempt_for(new) is None


@pytest.mark.parametrize("change", [{"email": "new@example.org"}, {"password": "replacement"}])
def test_first_edit_keeps_the_whole_account_after_environment_changes(
    client_als: Als, session: Session, anlage: None, monkeypatch: pytest.MonkeyPatch,
    change: dict[str, str],
) -> None:
    monkeypatch.setenv("THERMOCTL_MEROSS_EMAIL", "initial@example.org")
    monkeypatch.setenv("THERMOCTL_MEROSS_PASSWORD", "initial")
    monkeypatch.setenv("THERMOCTL_MEROSS_API_BASE", "https://initial.example.org")
    get_settings.cache_clear()
    client = client_als(RECHTE)
    client.app.state.shadow_loop_running = True  # type: ignore[attr-defined]

    saved = _call(client, "PUT", ROUTE, change)
    assert saved.status_code == 200
    assert saved.json()["source"] == "oberflaeche"

    monkeypatch.setenv("THERMOCTL_MEROSS_EMAIL", "other@example.org")
    monkeypatch.setenv("THERMOCTL_MEROSS_PASSWORD", "other")
    monkeypatch.setenv("THERMOCTL_MEROSS_API_BASE", "https://other.example.org")
    get_settings.cache_clear()
    account = _effektiv(session)
    assert account.meross_email == change.get("email", "initial@example.org")
    assert account.meross_password is not None
    assert account.meross_password.get_secret_value() == change.get("password", "initial")
    assert account.meross_api_base == "https://initial.example.org"

    deleted = _call(client, "DELETE", ROUTE)
    assert deleted.json()["api_base"] == STANDARD
    assert _effektiv(session).meross_api_base == STANDARD
