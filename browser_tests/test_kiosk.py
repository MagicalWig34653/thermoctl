"""Kiosk-Einlösung und -Ansicht: das Wandtablett öffnet die Adresse mit dem Token."""

from __future__ import annotations

import os
import re
import time
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Literal
from zoneinfo import ZoneInfo

import pytest
from playwright.sync_api import Browser, BrowserContext, Page, expect
from sqlalchemy import select

from browser_tests import seed
from browser_tests.conftest import LiveServer, _record_console_error, sign_in
from tests.helpers import sensor_status_of, source
from thermoctl.db.models.identity import User
from thermoctl.db.models.lookup import OperatingMode
from thermoctl.db.models.override import ZoneOverride
from thermoctl.db.models.state import ShadowDecision, ZoneState
from thermoctl.db.models.zone import Zone
from thermoctl.domain.kiosk import issue_kiosk_token

pytestmark = pytest.mark.browser


@pytest.fixture(autouse=True, scope="module")
def _wait_for_a_busy_machine() -> Iterator[None]:
    """Fast jede Prüfung hier wartet auf die erste Antwort von `/kiosk-api/state`. Auf voller
    Maschine dauert die länger als Playwrights 5 s (Karte B1DFEEDE); 30 s wie bei Klicks.
    Nur die Obergrenze: Erfüllte Prüfungen laufen sofort weiter."""
    expect.set_options(timeout=30_000)
    yield
    expect.set_options(timeout=None)


def _issue(live_server: LiveServer, zone_name: str) -> str:
    with live_server.session() as session:
        zone = seed.create_constant_schedule_zone(session, zone_name)
        admin = session.scalar(select(User).where(User.username == live_server.admin_username))
        assert admin is not None
        _token, plaintext = issue_kiosk_token(
            session, admin, "Browsertest-Kiosk", [zone.id], control_allowed=True, expires_at=None
        )
        session.commit()
    return plaintext


def test_the_kiosk_link_sets_the_cookie_and_shows_the_zone(
    browser: Browser, live_server: LiveServer
) -> None:
    plaintext = _issue(live_server, "Kiosk-Raum")
    context = browser.new_context(base_url=live_server.base_url, color_scheme="light")
    errors: list[str] = []
    page = context.new_page()
    page.on("console", lambda message: _record_console_error(errors, message))
    page.goto(f"/kiosk/{plaintext}")
    expect(page).to_have_url(re.compile(r"/app/kiosk"))
    expect(page.get_by_text("Kiosk-Raum").first).to_be_visible()
    # Das Token steht nicht mehr in der Adresse.
    assert plaintext not in page.url
    context.close()
    assert not errors, errors


def test_an_invalid_kiosk_link_shows_the_plain_notice(
    browser: Browser, live_server: LiveServer
) -> None:
    context = browser.new_context(base_url=live_server.base_url, color_scheme="light")
    page = context.new_page()
    response = page.goto("/kiosk/gibt-es-nicht")
    assert response is not None and response.status == 401
    expect(page.get_by_text("Dieser Zugang ist nicht mehr gültig")).to_be_visible()
    context.close()


def _issue_panel_rooms(live_server: LiveServer, suffix: str) -> str:
    """Drei Räume: im Ziel, Fenster offen, Ersatzquelle (Notbetrieb-Banner).

    Namen klein nach dem Bindestrich: `create_zone` setzt `display_name` per `capitalize()`.
    """
    now = datetime.now(UTC).replace(tzinfo=None, second=0, microsecond=0)
    with live_server.session() as session:
        ruhig = seed.create_constant_schedule_zone(session, f"Ruhig-{suffix}")
        fenster = seed.create_constant_schedule_zone(session, f"Fenster-{suffix}")
        ersatz = seed.create_emergency_zone(session, f"Ersatz-{suffix}", f"Ersatzfühler {suffix}")
        ok = sensor_status_of(session).id
        for zone, window in ((ruhig, False), (fenster, True), (ersatz, False)):
            session.add(
                ZoneState(
                    zone_id=zone.id,
                    temperature_c=Decimal("25.0"),  # über jedem üblichen Sollwert: „Im Ziel“
                    measured_at=now,
                    sensor_status_id=ok,
                    window_open=window,
                    updated_at=now,
                )
            )
            session.add(
                ShadowDecision(
                    decided_at=now,
                    zone_id=zone.id,
                    setpoint_reason="Zeitplan",
                    would_heat=False,
                    outcome_code="aus",
                    reason="Sollwert ist erreicht.",
                )
            )
        admin = session.scalar(select(User).where(User.username == live_server.admin_username))
        assert admin is not None
        _token, plaintext = issue_kiosk_token(
            session,
            admin,
            f"Browsertest-Panel {suffix}",
            [ruhig.id, fenster.id, ersatz.id],
            control_allowed=True,
            expires_at=None,
        )
        session.commit()
    return plaintext


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_the_panel_explains_its_status_and_leaves_room_for_the_rooms(
    browser: Browser, live_server: LiveServer, scheme: Literal["light", "dark"]
) -> None:
    """Karte A9957BC1 am 480x480-Panel: Klartext statt „Aus“, Legende zum Punkt,
    Hinweise (Fenster, Notbetrieb) auf der Übersicht, Anzeige-Umschalter eingeklappt."""
    plaintext = _issue_panel_rooms(live_server, scheme)
    context = browser.new_context(
        base_url=live_server.base_url,
        viewport={"width": 480, "height": 480},
        has_touch=True,
        color_scheme=scheme,
    )
    errors: list[str] = []
    page = context.new_page()
    page.on("console", lambda message: _record_console_error(errors, message))
    page.goto(f"/kiosk/{plaintext}")
    page.goto("/app/kiosk?ansicht=panel")
    tiles = page.get_by_test_id("kiosk-tiles")
    ruhig = tiles.get_by_role("button", name=re.compile(f"^Ruhig-{scheme}:"))
    fenster = tiles.get_by_role("button", name=re.compile(f"^Fenster-{scheme}:"))
    ersatz = tiles.get_by_role("button", name=re.compile(f"^Ersatz-{scheme}:"))

    # Klartext statt des mehrdeutigen „Aus“.
    expect(ruhig).to_contain_text("Im Ziel")
    expect(tiles.get_by_text("Aus", exact=True)).to_have_count(0)
    # Hinweise stehen auf der Kachel, nicht erst im geöffneten Raum.
    expect(fenster).to_contain_text("Fenster offen")
    # Die Notfallstufe in Worten für Mitbewohner, nicht als Fachwort (Abnahme B2).
    expect(ersatz).to_contain_text("Fühler ohne Wert, Ersatz misst")
    expect(tiles.get_by_text("Ersatzquelle", exact=True)).to_have_count(0)
    # Die Legende erklärt Punkt und Warnsymbol.
    legend = page.get_by_test_id("kiosk-legend")
    expect(legend).to_contain_text("Heizanforderung")
    # Dieselben Wörter wie der Status der Kacheln (Abnahme B4).
    expect(legend).to_contain_text("Im Ziel / Keine Heizanforderung")
    expect(legend).to_contain_text("Noch nicht entschieden")
    expect(legend).to_contain_text("Hinweis: Raum antippen")

    # Die Umschalter sind eingeklappt; die erste Kachel beginnt weit oben.
    toggle = page.get_by_role("button", name="Anzeige")
    expect(toggle).to_have_attribute("aria-expanded", "false")
    expect(page.get_by_role("button", name="Tafel", exact=True)).to_be_hidden()
    # Vorher lag die erste Kachel unter Titel und vier Umschaltern; jetzt steht über ihr nur
    # noch Kopf und Legende (zweizeilig bei 480 px). Die Kacheln sind nach Namen sortiert.
    box = tiles.get_by_role("button").first.bounding_box()
    assert box is not None and box["y"] < 150, box
    toggle.click()
    expect(toggle).to_have_attribute("aria-expanded", "true")
    # Escape klappt wieder ein; der Fokus landet auf „Anzeige“, nicht im Nichts.
    page.get_by_role("button", name="Panel", exact=True).focus()
    page.keyboard.press("Escape")
    expect(toggle).to_have_attribute("aria-expanded", "false")
    expect(toggle).to_be_focused()
    toggle.click()
    page.get_by_role("button", name="Tafel", exact=True).click()
    expect(page.get_by_role("button", name="Anzeige")).to_be_focused()

    # Die Tafel zeigt denselben Klartext im Chip.
    card = page.locator("section", has=page.get_by_role("heading", name=f"Fenster-{scheme}"))
    expect(card.get_by_test_id("kiosk-status")).to_have_text("Fenster offen")
    expect(page.get_by_test_id("kiosk-status").filter(has_text=re.compile("^Aus$"))).to_have_count(
        0
    )
    context.close()
    assert not errors, errors


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_room_card_and_kiosk_use_the_same_status_words(
    browser: Browser, live_server: LiveServer, scheme: Literal["light", "dark"]
) -> None:
    """Karte 7F06CDBB: derselbe Raum heißt auf der Raumkarte wie auf der Kiosk-Kachel."""
    suffix = f"woerter-{scheme}"
    plaintext = _issue_panel_rooms(live_server, suffix)
    context = browser.new_context(base_url=live_server.base_url, color_scheme=scheme)
    errors: list[str] = []
    page = context.new_page()
    page.on("console", lambda message: _record_console_error(errors, message))
    sign_in(page, "/login", live_server.admin_username, live_server.admin_password)
    page.goto("/app/")
    words = {
        "Ruhig": "Im Ziel",
        "Fenster": "Fenster offen",
        "Ersatz": "Fühler ohne Wert, Ersatz misst",
    }
    for room, word in words.items():
        card = page.get_by_role("link", name=f"{room}-{suffix}, Details öffnen")
        expect(card).to_contain_text(word)
    # Das Kennzeichen nur einmal; die Zeile darunter wiederholt es nicht, sondern nennt das
    # Alter des Ersatzwerts (docs/entscheidungen.md, U-Bündel 2, B2/B8).
    ersatz = page.get_by_role("link", name=f"Ersatz-{suffix}, Details öffnen")
    expect(ersatz.get_by_text(words["Ersatz"], exact=True)).to_have_count(1)
    expect(ersatz.get_by_test_id("measurement-line")).to_have_text(
        re.compile(r"^Ersatz misst \(.+\)$")
    )
    page.goto(f"/kiosk/{plaintext}")
    page.goto("/app/kiosk?ansicht=panel")
    tiles = page.get_by_test_id("kiosk-tiles")
    for room, word in words.items():
        tile = tiles.get_by_role("button", name=re.compile(f"^{room}-{suffix}:"))
        expect(tile).to_contain_text(word)
    context.close()
    assert not errors, errors


def test_operating_mode_off_is_said_only_once(browser: Browser, live_server: LiveServer) -> None:
    """Karte 7F06CDBB, Nit: unter „Betriebsart Aus“ nicht noch einmal „Aus“."""
    plaintext = _issue(live_server, "Auszustand")
    with live_server.session() as session:
        zone = session.scalar(select(Zone).where(Zone.name == "Auszustand"))
        assert zone is not None
        zone.operating_mode = session.scalar(
            select(OperatingMode).where(OperatingMode.code == "off")
        )
        now = datetime.now(UTC).replace(tzinfo=None, microsecond=0)
        session.add(
            ZoneState(
                zone_id=zone.id,
                temperature_c=Decimal("20.0"),
                measured_at=now,
                sensor_status_id=sensor_status_of(session).id,
                updated_at=now,
            )
        )
        session.commit()
    context = browser.new_context(base_url=live_server.base_url)
    page = context.new_page()
    sign_in(page, "/login", live_server.admin_username, live_server.admin_password)
    page.goto("/app/")
    card = page.get_by_role("link", name="Auszustand, Details öffnen")
    expect(card).to_contain_text("Betriebsart Aus")
    expect(card.get_by_text("Aus", exact=True)).to_have_count(0)
    expect(card.get_by_text("Frostschutz", exact=True)).to_be_visible()
    page.goto(f"/kiosk/{plaintext}")
    page.goto("/app/kiosk?ansicht=tafel")
    section = page.locator("section", has=page.get_by_role("heading", name="Auszustand"))
    expect(section.get_by_test_id("kiosk-status")).to_have_text("Betriebsart Aus")
    expect(section.get_by_text(re.compile(r"· Aus$"))).to_have_count(0)
    # Karte E755E4A2, N1: klar sagen, was gilt; was bei „Aus“ nicht wirkt, steht nicht da.
    expect(section.get_by_text("Frostschutz hält den Raum auf")).to_be_visible()
    expect(section.get_by_text("Soll", exact=True)).to_have_count(0)
    expect(section.get_by_role("button", name=re.compile("Sollwert Auszustand"))).to_have_count(0)
    expect(section.get_by_role("button", name="Nächste Schaltung vorziehen")).to_have_count(0)
    page.goto("/app/kiosk?ansicht=panel")
    tile = page.get_by_test_id("kiosk-tiles").get_by_role("button", name=re.compile("Auszustand"))
    expect(tile).to_contain_text("Frostschutz")
    expect(tile).not_to_contain_text("Soll")
    # N3: kein Kreis, den die Legende anders nennt.
    expect(tile.locator(".kiosk-dot")).to_have_count(0)
    context.close()


def test_status_chips_sit_below_the_room_name_on_the_board(
    browser: Browser, live_server: LiveServer
) -> None:
    """Karte E755E4A2, N6: kurze und lange Chips stehen an derselben Stelle."""
    plaintext = _issue(live_server, "Chiplage")
    context = browser.new_context(
        base_url=live_server.base_url, viewport={"width": 1280, "height": 900}
    )
    page = context.new_page()
    page.goto(f"/kiosk/{plaintext}")
    page.goto("/app/kiosk?ansicht=tafel")
    name = page.get_by_role("heading", name="Chiplage").bounding_box()
    chip = page.get_by_test_id("kiosk-status").bounding_box()
    assert name is not None and chip is not None
    assert chip["y"] >= name["y"] + name["height"]
    assert abs(chip["x"] - name["x"]) < 1
    context.close()


@pytest.mark.parametrize("width", [390, 1280])
def test_long_window_badge_is_not_cut_off(
    browser: Browser, live_server: LiveServer, width: int
) -> None:
    """Das längste Fensterwort bricht auf der Raumkarte um, statt abgeschnitten zu werden."""
    name = f"Langwort-{width}"
    with live_server.session() as session:
        zone = seed.create_constant_schedule_zone(session, name)
        now = datetime.now(UTC).replace(tzinfo=None, microsecond=0)
        session.add(
            ZoneState(
                zone_id=zone.id,
                temperature_c=Decimal("18.0"),
                measured_at=now,
                sensor_status_id=sensor_status_of(session).id,
                window_open=True,
                window_open_by_temperature=True,
                window_alarm=True,
                updated_at=now,
            )
        )
        session.commit()
    context = browser.new_context(base_url=live_server.base_url)
    page = context.new_page()
    sign_in(page, "/login", live_server.admin_username, live_server.admin_password)
    page.set_viewport_size({"width": width, "height": 900})
    page.goto("/app/")
    card = page.get_by_role("link", name=f"{name}, Details öffnen")
    badge = card.get_by_text("Fenster vergessen · vermutlich offen (Temperaturverlauf)")
    expect(badge).to_be_visible()
    assert badge.evaluate(
        "e => { const b = e.closest('[data-slot=badge]') ?? e;"
        " const c = e.closest('a').getBoundingClientRect();"
        " return b.scrollWidth <= b.clientWidth && b.getBoundingClientRect().right <= c.right }"
    )
    context.close()


def test_a_locked_room_says_why_and_where_to_change_it(
    browser: Browser, live_server: LiveServer
) -> None:
    """Karte CC9B8866: Die Sperre ist auf der Tafel zu sehen und nennt den Weg."""
    plaintext = _issue(live_server, "Gesperrt")
    with live_server.session() as session:
        zone = session.scalar(select(Zone).where(Zone.name == "Gesperrt"))
        assert zone is not None
        zone.operating_mode = session.scalar(
            select(OperatingMode).where(OperatingMode.code == "off")
        )
        session.commit()
    context = browser.new_context(base_url=live_server.base_url, color_scheme="light")
    page = context.new_page()
    page.goto(f"/kiosk/{plaintext}")
    page.goto("/app/kiosk?ansicht=tafel")
    lock = page.get_by_test_id("kiosk-lock")
    expect(lock).to_be_visible()
    expect(lock).to_contain_text("Sollwert gesperrt.")
    expect(lock).to_contain_text("Ändern nur in thermoctl › Raum.")
    expect(page.get_by_role("button", name=re.compile("Sollwert .* anheben"))).to_have_count(0)
    context.close()


def _override_until(live_server: LiveServer, zone_name: str, ends_in: timedelta) -> None:
    now = datetime.now(UTC).replace(tzinfo=None, second=0, microsecond=0)
    with live_server.session() as session:
        zone = session.scalar(select(Zone).where(Zone.name == zone_name))
        assert zone is not None
        session.add(
            ZoneOverride(
                zone_id=zone.id,
                temperature_c=Decimal("17.0"),
                starts_at=now,
                ends_at=now + ends_in,
                source_id=source(session).id,
            )
        )
        session.commit()


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_the_room_dialog_names_the_day_of_a_longer_override(
    browser: Browser, live_server: LiveServer, scheme: Literal["light", "dark"]
) -> None:
    """Nachtrag U1: Endet die Übersteuerung nicht heute, nennt der Streifen den Tag."""
    name = f"Uebermorgen-{scheme}"
    plaintext = _issue(live_server, name)
    _override_until(live_server, name, timedelta(days=3))
    context = browser.new_context(
        base_url=live_server.base_url,
        viewport={"width": 480, "height": 480},
        has_touch=True,
        color_scheme=scheme,
    )
    errors: list[str] = []
    page = context.new_page()
    page.on("console", lambda message: _record_console_error(errors, message))
    page.goto(f"/kiosk/{plaintext}")
    page.goto("/app/kiosk?ansicht=panel")
    page.get_by_test_id("kiosk-tiles").get_by_role("button", name=re.compile(f"^{name}:")).click()
    strip = page.get_by_role("dialog").get_by_text(re.compile("^Übersteuert bis"))
    expect(strip).to_have_text(
        re.compile(r"^Übersteuert bis (Mo|Di|Mi|Do|Fr|Sa|So)\., \d\d\.\d\d\., \d\d:\d\d Uhr$")
    )
    context.close()
    assert not errors, errors


def test_an_offline_kiosk_always_names_the_day_of_an_override(
    browser: Browser, live_server: LiveServer
) -> None:
    """Ohne Verbindung bleibt die Serverzeit stehen: „bis 07:37 Uhr“ von gestern läse sich wie
    heute. Offline steht deshalb immer der Tag dabei."""
    name = "Funkloch"
    plaintext = _issue(live_server, name)
    _override_until(live_server, name, timedelta(minutes=5))
    context = browser.new_context(
        base_url=live_server.base_url, viewport={"width": 480, "height": 480}, has_touch=True
    )
    page = context.new_page()
    page.clock.install()
    page.goto(f"/kiosk/{plaintext}")
    page.goto("/app/kiosk?ansicht=panel")
    zone = ZoneInfo(page.request.get("/kiosk-api/state").json()["timezone"])
    if datetime.now(zone).date() != (datetime.now(zone) + timedelta(minutes=5)).date():
        pytest.skip("Kurz vor Mitternacht endet die Übersteuerung nicht mehr heute.")
    tile = page.get_by_test_id("kiosk-tiles").get_by_role("button", name=re.compile(f"^{name}:"))
    tile.click()
    strip = page.get_by_role("dialog").get_by_text(re.compile("^Übersteuert bis"))
    expect(strip).to_have_text(re.compile(r"^Übersteuert bis \d\d:\d\d Uhr$"))
    page.get_by_role("button", name="Zurück zur Übersicht").click()

    _go_offline(page, context)
    tile.click()
    expect(strip).to_have_text(
        re.compile(r"^Übersteuert bis (Mo|Di|Mi|Do|Fr|Sa|So)\., \d\d\.\d\d\., \d\d:\d\d Uhr$")
    )
    context.close()


def _go_offline(page: Page, context: BrowserContext, jump: str | None = None) -> None:
    """Kappt die Verbindung (optional nach einem Zeitsprung) und wartet auf die Offline-Meldung."""
    # Erst wenn die erste Antwort da ist: vorher gibt es keinen Stand, der veralten könnte, die
    # Ansicht zeigt dann „Keine Daten“ ohne Streifen (Karte B1DFEEDE, unter Last der Normalfall).
    expect(page.get_by_test_id("kiosk-tiles")).to_be_visible()
    context.route("**/kiosk-api/**", lambda route: route.abort())
    if jump is not None:
        page.clock.fast_forward(jump)
    banner = page.get_by_test_id("kiosk-offline")
    # Erst der zweite Fehlschlag in Folge gilt als unterbrochen. Läuft beim Vorspulen der vorige
    # Abruf noch (Last), lässt der Takt den Schlag aus; deshalb bis zur Meldung weiterspulen.
    deadline = time.monotonic() + 30
    while not banner.is_visible() and time.monotonic() < deadline:
        page.clock.run_for(21_000)
        page.wait_for_timeout(100)
    expect(banner).to_be_visible()


@pytest.mark.parametrize("delay_ms", [3000, 7000])
def test_going_offline_waits_for_the_first_answer(
    browser: Browser, live_server: LiveServer, delay_ms: int
) -> None:
    """Karte B1DFEEDE: Kommt die erste Antwort erst spät (volle Maschine), darf das Kappen
    nicht davor passieren. Sonst steht „Keine Daten“ da und der Streifen erscheint nie."""
    plaintext = _issue(live_server, f"Spaetstarter-{delay_ms}")
    context = browser.new_context(
        base_url=live_server.base_url, viewport={"width": 480, "height": 480}, has_touch=True
    )
    page = context.new_page()
    page.clock.install()
    page.add_init_script(
        """const echt = window.fetch;
        window.fetch = (...args) => String(args[0]).includes('/kiosk-api/state')
          ? new Promise((weiter) => setTimeout(weiter, DELAY)).then(() => echt(...args))
          : echt(...args);""".replace("DELAY", str(delay_ms))
    )
    page.goto(f"/kiosk/{plaintext}")
    page.goto("/app/kiosk?ansicht=panel")
    _go_offline(page, context)
    context.close()


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_the_room_dialog_says_why_the_buttons_are_disabled_when_offline(
    browser: Browser, live_server: LiveServer, scheme: Literal["light", "dark"]
) -> None:
    """Karte 8FEF88D9: Der Dialog deckt den Streifen der Übersicht zu; ohne eigenen Hinweis
    stehen dort ausgegraute Knöpfe ohne Begründung."""
    name = f"Funkloch-dialog-{scheme}"
    plaintext = _issue(live_server, name)
    context = browser.new_context(
        base_url=live_server.base_url,
        viewport={"width": 480, "height": 480},
        has_touch=True,
        color_scheme=scheme,
    )
    page = context.new_page()
    page.clock.install()
    page.goto(f"/kiosk/{plaintext}")
    page.goto("/app/kiosk?ansicht=panel")
    tile = page.get_by_test_id("kiosk-tiles").get_by_role("button", name=re.compile(f"^{name}:"))
    _go_offline(page, context)
    tile.click()
    dialog = page.get_by_role("dialog")
    expect(dialog).to_be_visible()
    strip = dialog.get_by_test_id("kiosk-offline")
    expect(strip).to_be_visible()
    expect(strip).to_contain_text("Verbindung unterbrochen")
    expect(strip).to_contain_text("Keine Verbindung")
    expect(page.get_by_test_id("kiosk-offline")).to_have_count(1)
    context.close()


def test_an_outage_since_yesterday_names_the_day(browser: Browser, live_server: LiveServer) -> None:
    """Beginnt der Ausfall vor heute, steht neben der Uhrzeit der Tag (Wochentag, Datum)."""
    name = "Funkloch-gestern"
    plaintext = _issue(live_server, name)
    context = browser.new_context(
        base_url=live_server.base_url, viewport={"width": 480, "height": 480}, has_touch=True
    )
    page = context.new_page()
    page.clock.install()
    page.goto(f"/kiosk/{plaintext}")
    page.goto("/app/kiosk?ansicht=panel")
    _go_offline(page, context, jump="26:00:00")
    page.get_by_test_id("kiosk-tiles").get_by_role("button", name=re.compile(f"^{name}:")).click()
    strip = page.get_by_role("dialog").get_by_test_id("kiosk-offline")
    expect(strip).to_contain_text(
        re.compile(r"seit (Mo|Di|Mi|Do|Fr|Sa|So)\., \d\d\.\d\d\., \d\d:\d\d Uhr")
    )
    context.close()


def _issue_measured(live_server: LiveServer, zone_name: str) -> str:
    """Ein Raum mit echtem Messwert, damit Bilder nicht „Kein Messwert“ zeigen."""
    plaintext = _issue(live_server, zone_name)
    now = datetime.now(UTC).replace(tzinfo=None, second=0, microsecond=0)
    with live_server.session() as session:
        zone = session.scalar(select(Zone).where(Zone.name == zone_name))
        assert zone is not None
        session.add(
            ZoneState(
                zone_id=zone.id,
                temperature_c=Decimal("19.5"),
                measured_at=now,
                sensor_status_id=sensor_status_of(session).id,
                window_open=False,
                updated_at=now,
            )
        )
        session.add(
            ShadowDecision(
                decided_at=now,
                zone_id=zone.id,
                setpoint_reason="Zeitplan",
                would_heat=True,
                outcome_code="an",
                reason="Unter Sollwert.",
            )
        )
        session.commit()
    return plaintext


def test_a_standing_offline_strip_names_the_day_after_midnight(
    browser: Browser, live_server: LiveServer
) -> None:
    """Das Panel bleibt über Nacht stehen: Der Streifen erscheint heute ohne Tag und nennt ihn,
    sobald die Geräteuhr den Tag wechselt, ohne dass jemand etwas antippt."""
    plaintext = _issue_measured(live_server, "Standuhr")
    context = browser.new_context(
        base_url=live_server.base_url, viewport={"width": 480, "height": 480}, has_touch=True
    )
    page = context.new_page()
    page.clock.install()
    page.goto(f"/kiosk/{plaintext}")
    page.goto("/app/kiosk?ansicht=panel")
    _go_offline(page, context)
    strip = page.get_by_test_id("kiosk-offline")
    expect(strip).to_contain_text(re.compile(r"seit \d\d:\d\d Uhr\."))
    page.clock.fast_forward("26:00:00")
    page.clock.run_for(31_000)
    expect(strip).to_contain_text(
        re.compile(r"seit (Mo|Di|Mi|Do|Fr|Sa|So)\., \d\d\.\d\d\., \d\d:\d\d Uhr")
    )
    context.close()


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_offline_dialog_pictures_for_the_card(
    browser: Browser, live_server: LiveServer, scheme: Literal["light", "dark"]
) -> None:
    """Bilder für die Abnahme (Karte 8FEF88D9): Raum mit Messwert, gesperrte Knöpfe sichtbar,
    Ausfall seit gestern. Schreibt nach THERMOCTL_BILDER, sonst nur Prüfung."""
    name = f"Messwert-{scheme}"
    plaintext = _issue_measured(live_server, name)
    context = browser.new_context(
        base_url=live_server.base_url,
        viewport={"width": 480, "height": 860},
        has_touch=True,
        color_scheme=scheme,
    )
    page = context.new_page()
    page.clock.install()
    page.goto(f"/kiosk/{plaintext}")
    page.goto("/app/kiosk?ansicht=panel")
    _go_offline(page, context, jump="26:00:00")
    out = os.environ.get("THERMOCTL_BILDER")
    if out:
        page.screenshot(path=f"{out}/uebersicht-seit-gestern-{scheme}.png")
    page.get_by_test_id("kiosk-tiles").get_by_role("button", name=re.compile(f"^{name}:")).click()
    dialog = page.get_by_role("dialog")
    expect(dialog.get_by_test_id("kiosk-offline")).to_contain_text("seit ")
    expect(dialog.get_by_role("button", name="Nächste Schaltung vorziehen")).to_be_disabled()
    if out:
        page.screenshot(path=f"{out}/dialog-seit-gestern-{scheme}.png")
    context.close()
