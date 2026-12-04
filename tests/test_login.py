import ast
import asyncio
import threading
from datetime import timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

import thermoctl.web.shared.login
from tests.helpers import create_settings
from thermoctl.auth.csrf import CSRF_COOKIE_NAME, CSRF_HEADER, csrf_token
from thermoctl.config import Settings
from thermoctl.db.base import utcnow
from thermoctl.db.models.credential import Session_
from thermoctl.db.models.operations import AuditEvent
from thermoctl.domain.credentials.sessions import COOKIE_NAME, create_session

# Beim Import festgehalten, bevor die autouse-Fixture aus conftest.py die Wartezeit
# für jeden Test durch eine Attrappe ersetzt. Ein Test, der die echte Wartezeit
# prüfen will, braucht genau diese Fassung -- sonst misst er die Attrappe.
_ECHTE_WARTEZEIT = thermoctl.web.shared.login.sleep


def _csrf(client: TestClient, settings: Settings) -> dict[str, str]:
    """Der Token, den die Oberfläche aus dem Cookie liest und mitschickt.

    Nach einer echten Anmeldung steht er im CSRF-Cookie. Setzt ein Test seine
    Sitzung dagegen unmittelbar (client_als), gibt es das Cookie nicht -- dann
    wird der Token aus dem Sitzungsgeheimnis abgeleitet, so wie der Server es tut.
    """
    token = client.cookies.get(CSRF_COOKIE_NAME)
    if token is None:
        geheimnis = client.cookies.get(COOKIE_NAME)
        assert geheimnis is not None
        token = csrf_token(geheimnis, settings.secret_key.get_secret_value())
    return {CSRF_HEADER: token}


def test_login_with_the_correct_password(client: TestClient, user) -> None:
    response = client.post(
        "/ui-api/login", json={"username": "lino", "password": "passwort-lang-genug"}
    )
    assert response.status_code == 200
    assert "thermoctl_session" in response.cookies


def test_login_with_the_wrong_password_fails(client: TestClient, user) -> None:
    response = client.post(
        "/ui-api/login", json={"username": "lino", "password": "falsch-aber-lang"}
    )
    assert response.status_code == 401
    assert "thermoctl_session" not in response.cookies


def test_the_error_message_does_not_reveal_whether_the_user_exists(
    client: TestClient, user
) -> None:
    a = client.post("/ui-api/login", json={"username": "lino", "password": "falsch-aber-lang"})
    b = client.post(
        "/ui-api/login", json={"username": "gibtsnicht", "password": "falsch-aber-lang"}
    )
    assert a.status_code == b.status_code == 401
    assert a.text == b.text


def test_cookie_is_httponly_and_samesite(client: TestClient, user) -> None:
    response = client.post(
        "/ui-api/login", json={"username": "lino", "password": "passwort-lang-genug"}
    )
    header = response.headers["set-cookie"].lower()
    assert "httponly" in header
    assert "samesite=lax" in header


def test_cookie_does_not_contain_the_stored_hash(
    client: TestClient, user, session: Session
) -> None:
    response = client.post(
        "/ui-api/login", json={"username": "lino", "password": "passwort-lang-genug"}
    )
    stored = session.query(Session_).one().token_hash
    assert stored not in response.headers["set-cookie"]


def test_an_inactive_user_cannot_get_in(client: TestClient, user, session: Session) -> None:
    user.is_active = False
    session.flush()
    response = client.post(
        "/ui-api/login", json={"username": "lino", "password": "passwort-lang-genug"}
    )
    assert response.status_code == 401


def test_an_inactive_user_costs_the_same_password_check_as_an_active_one(
    client: TestClient, user, session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Kein Zeit-Orakel: Ein deaktiviertes Konto wird nicht schneller abgewiesen, weil die
    Passwortprüfung übersprungen würde (Kurzschluss `is_active and verify`)."""
    checks: list[str] = []
    real = thermoctl.web.shared.login.verify_password

    def counting(password: str, hashed: str) -> bool:
        checks.append(password)
        return real(password, hashed)

    monkeypatch.setattr(thermoctl.web.shared.login, "verify_password", counting)
    user.is_active = False
    session.flush()

    response = client.post(
        "/ui-api/login", json={"username": "lino", "password": "passwort-lang-genug"}
    )

    assert response.status_code == 401
    assert checks == ["passwort-lang-genug"]


def test_a_name_that_cannot_be_encoded_is_a_failed_login_not_a_crash(
    client: TestClient, user
) -> None:
    """`"\\ud800"` is valid JSON but a lone surrogate: the lookup in the database would raise."""
    for body in (
        '{"username": "\\ud800", "password": "passwort-lang-genug"}',
        '{"username": "lino", "password": "\\udfff"}',
    ):
        response = client.post(
            "/ui-api/login", content=body, headers={"content-type": "application/json"}
        )
        assert response.status_code == 401


def test_logging_out_revokes_the_session(client: TestClient, user, session: Session) -> None:
    client.post("/ui-api/login", json={"username": "lino", "password": "passwort-lang-genug"})
    # The application itself hands out the valid token through its own,
    # non-httpOnly cookie -- exactly what the Svelte app reads
    # and send back as a header.
    token = client.cookies[CSRF_COOKIE_NAME]
    client.post("/ui-api/logout", headers={"X-CSRF-Token": token})
    assert session.query(Session_).one().revoked_at is not None


def test_logout_answers_json_and_clears_both_cookies(client: TestClient, user) -> None:
    client.post("/ui-api/login", json={"username": "lino", "password": "passwort-lang-genug"})
    token = client.cookies[CSRF_COOKIE_NAME]

    response = client.post("/ui-api/logout", headers={"X-CSRF-Token": token})

    assert response.status_code == 200
    assert response.json() == {"ok": True}
    cookies = response.headers.get_list("set-cookie")
    assert any(COOKIE_NAME in entry and "Max-Age=0" in entry for entry in cookies)
    assert any(CSRF_COOKIE_NAME in entry and "Max-Age=0" in entry for entry in cookies)


def test_a_logout_without_a_csrf_token_is_not_carried_out(
    client: TestClient, user, session: Session
) -> None:
    """Refused as before -- but no longer a dead end.

    These two tests asserted a plain 403, and that was exactly the behaviour reported
    from use: with a stale page, the way *out* of it was blocked as well. `/ui-api/logout` is
    a recovery path now: the request is still not carried out (the session row keeps
    its `revoked_at`), the cookies are cleared, and the browser lands on the login
    form.
    """
    client.post("/ui-api/login", json={"username": "lino", "password": "passwort-lang-genug"})

    response = client.post("/ui-api/logout")

    assert response.status_code == 403
    assert response.json()["stale"] is True
    cookies = response.headers.get_list("set-cookie")
    assert any(COOKIE_NAME in entry and "Max-Age=0" in entry for entry in cookies)
    assert session.query(Session_).one().revoked_at is None, (
        "Ohne gültiges Token darf keine Sitzung serverseitig widerrufen werden"
    )


def test_a_logout_with_a_token_from_a_foreign_session_revokes_nothing(
    client: TestClient, user, session: Session, settings: Settings
) -> None:
    """A foreign token proves nothing, so it must not end somebody else's session.

    What it may do is clear the cookies of the browser it came from -- the deliberate
    concession that keeps a stale page from stranding its user. Whose session dies is
    the point here: nobody's.
    """
    client.post("/ui-api/login", json={"username": "lino", "password": "passwort-lang-genug"})
    _foreign_session, foreign_secret = create_session(session, user, 3600)
    foreign_token = csrf_token(foreign_secret, settings.secret_key.get_secret_value())

    response = client.post("/ui-api/logout", headers={"X-CSRF-Token": foreign_token})

    assert response.status_code == 403
    assert [s.revoked_at for s in session.query(Session_).all()] == [None, None]


def test_login_and_failed_attempt_land_in_the_audit_log(
    client: TestClient, user, session: Session
) -> None:
    client.post("/ui-api/login", json={"username": "lino", "password": "falsch-aber-lang"})
    client.post("/ui-api/login", json={"username": "lino", "password": "passwort-lang-genug"})
    actions = [e.action for e in session.query(AuditEvent).all()]
    assert "login_failed" in actions
    assert "login" in actions


def test_the_password_appears_in_no_response(client: TestClient, user) -> None:
    response = client.post(
        "/ui-api/login", json={"username": "lino", "password": "passwort-lang-genug"}
    )
    assert "passwort-lang-genug" not in response.text


def test_failed_attempts_are_increasingly_delayed(client, user, monkeypatch) -> None:
    delays: list[float] = []

    async def merken(seconds: float) -> None:
        delays.append(seconds)

    monkeypatch.setattr("thermoctl.web.shared.login.sleep", merken)
    for _ in range(3):
        client.post("/ui-api/login", json={"username": "lino", "password": "falsch-aber-lang"})
    assert delays == sorted(delays)
    assert delays[-1] > delays[0]


def test_a_successful_login_resets_the_counter(client, session: Session, user) -> None:
    client.post("/ui-api/login", json={"username": "lino", "password": "falsch-aber-lang"})
    client.post("/ui-api/login", json={"username": "lino", "password": "passwort-lang-genug"})
    from thermoctl.web.shared.login import FEHLVERSUCHE

    assert FEHLVERSUCHE[thermoctl.web.shared.login.throttle_key(session, "lino")] == 0


def test_session_duration_comes_from_the_settings_row(
    client: TestClient, user, session: Session
) -> None:
    create_settings(session, session_duration_s=3600)
    # Truncated to whole seconds: MariaDB stores DATETIME with no precision
    # spec at second resolution and drops the fractional part. A
    # microsecond-precise comparison would fail there by milliseconds,
    # without anything actually being wrong.
    before_login = utcnow().replace(microsecond=0)
    client.post(
        "/ui-api/login",
        json={"username": "lino", "password": "passwort-lang-genug"},
    )
    after_login = utcnow().replace(microsecond=0) + timedelta(seconds=1)
    expiry = session.query(Session_).one().expires_at
    # 3600 s from the settings row instead of the built-in 14-day default.
    assert (before_login + timedelta(seconds=3600)) <= expiry
    assert expiry <= (after_login + timedelta(seconds=3600))


def test_password_verification_runs_even_for_an_unknown_user(
    client: TestClient, user, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Otherwise the response time would reveal which accounts exist.

    Argon2id is deliberately slow. If verification were skipped for an
    unknown username, the request would be measurably faster than for an
    existing one -- regardless of the message and wait time being the same.
    The test counts the calls instead of measuring time: timing measurements
    in tests are unreliable, but the underlying cause can be checked directly.
    """
    calls: list[str] = []
    real_verify = thermoctl.web.shared.login.verify_password

    def counting(plaintext: str, hash_value: str) -> bool:
        calls.append(hash_value)
        return real_verify(plaintext, hash_value)

    monkeypatch.setattr("thermoctl.web.shared.login.verify_password", counting)

    client.post("/ui-api/login", json={"username": "gibtsnicht", "password": "falsch-aber-lang"})
    assert len(calls) == 1, "no check happened for an unknown user"

    calls.clear()
    client.post("/ui-api/login", json={"username": "lino", "password": "falsch-aber-lang"})
    assert len(calls) == 1, "no check happened for a known user"


def test_the_login_delay_does_not_block_the_event_loop() -> None:
    """The wait must yield the loop, not stop it.

    Login runs on the same event loop as the control cycle. A blocking `time.sleep`
    here -- which is what stood here -- stops that loop for everyone: an
    unauthenticated caller could hold up heating decisions just by posting to /login
    repeatedly, and the actuators would sit in their last state while the controller
    is stalled. The test therefore lets the real delay run and checks that a second
    task got to run during it.
    """

    async def szenario() -> int:
        ticks = 0

        async def ticker() -> None:
            nonlocal ticks
            while True:
                await asyncio.sleep(0.005)
                ticks += 1

        läuft = asyncio.create_task(ticker())
        await _ECHTE_WARTEZEIT(0.1)
        läuft.cancel()
        return ticks

    assert asyncio.run(szenario()) > 0


def test_the_password_check_does_not_run_on_the_event_loop(
    client: TestClient, user, monkeypatch
) -> None:
    """Argon2id is deliberately expensive, and that cost must be paid off the loop.

    Same reason as the delay above, and it applies to every login attempt, not just
    to repeated ones -- an unknown username is checked against a throwaway hash and
    costs exactly as much.
    """
    threads: list[threading.Thread] = []

    def merken(passwort: str, hash_wert: str) -> bool:
        threads.append(threading.current_thread())
        return False

    monkeypatch.setattr("thermoctl.web.shared.login.verify_password", merken)
    client.post("/ui-api/login", json={"username": "lino", "password": "falsch-aber-lang"})

    assert threads
    assert all(t is not threading.main_thread() for t in threads)


def test_the_failure_counter_cannot_grow_without_bound(
    client: TestClient, session: Session, user, monkeypatch
) -> None:
    """The counter is keyed by whatever name was typed -- an attacker picks the keys.

    Without a bound, a stream of invented usernames grows the dict for as long as the
    process runs. Nobody would notice until the machine did.
    """
    monkeypatch.setattr(thermoctl.web.shared.login, "MAX_FEHLVERSUCHE_EINTRAEGE", 3)
    thermoctl.web.shared.login.FEHLVERSUCHE.clear()

    for nummer in range(10):
        client.post(
            "/ui-api/login", json={"username": f"erfunden-{nummer}", "password": "falsch-aber-lang"}
        )

    assert len(thermoctl.web.shared.login.FEHLVERSUCHE) == 3
    # Behalten wird das Jüngste: der Zähler soll das gerade laufende Raten bremsen.
    newest = thermoctl.web.shared.login.throttle_key(session, "erfunden-9")
    assert newest in thermoctl.web.shared.login.FEHLVERSUCHE


def test_every_cookie_the_service_sets_honours_the_secure_flag() -> None:
    """No cookie may be exempt from `secure_cookies`, not even a new one.

    The flag is off by default on purpose -- initial setup over `http://` would fail
    otherwise -- so behind TLS it has to be switched on, and then *every* cookie must
    follow. One that was written without it would go out unencrypted while the
    operator believes the setting covers them. Today all of them honour it; this test
    is here so the next one does too, in a file nobody thought to check.
    """
    verstöße: list[str] = []
    for quelle in Path("thermoctl").rglob("*.py"):
        baum = ast.parse(quelle.read_text(encoding="utf-8"))
        for knoten in ast.walk(baum):
            if not isinstance(knoten, ast.Call):
                continue
            aufruf = knoten.func
            if not (isinstance(aufruf, ast.Attribute) and aufruf.attr == "set_cookie"):
                continue
            benannt = {stichwort.arg for stichwort in knoten.keywords}
            if "secure" not in benannt:
                verstöße.append(f"{quelle}:{knoten.lineno}")

    assert not verstöße, "Diese set_cookie-Aufrufe setzen kein secure=: " + ", ".join(verstöße)
