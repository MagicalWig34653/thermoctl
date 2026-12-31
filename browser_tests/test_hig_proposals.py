"""HIG audit, the four approved proposals (card 404D31D2): as a person uses them.

Everyday words instead of system names, values with a unit and a switch, one way instead of two.
"""

from __future__ import annotations

import os
import re
from collections.abc import Iterator
from pathlib import Path

import pytest
from playwright.sync_api import Browser, Locator, Page, expect
from sqlalchemy import select

from browser_tests.live_server import LiveServer
from thermoctl.db.models.identity import User
from thermoctl.db.models.operations import Setting
from thermoctl.db.models.zone import Zone
from thermoctl.domain.kiosk import issue_kiosk_token
from tools.screenshot_seed import seed_demo
from tools.screenshots import _login

pytestmark = pytest.mark.browser

SIZES = {"phone": (390, 844), "desk": (1280, 900)}


@pytest.fixture(scope="module")
def demo(live_server: LiveServer) -> dict:
    with live_server.session() as session:
        return seed_demo(session, live_server.admin_password)


def _open(browser: Browser, server: LiveServer, size: str = "phone", scheme: str = "light", **more):
    width, height = SIZES[size]
    context = browser.new_context(
        base_url=server.base_url,
        viewport={"width": width, "height": height},
        locale="de-DE",
        color_scheme=scheme,
        reduced_motion="reduce",
        **more,
    )
    page = context.new_page()
    _login(page, server.admin_username, server.admin_password)
    return context, page


@pytest.fixture
def page(browser: Browser, live_server: LiveServer, demo: dict) -> Iterator[Page]:
    context, opened = _open(browser, live_server)
    yield opened
    context.close()


def _go(page: Page, path: str) -> None:
    page.goto(path)
    page.wait_for_load_state("networkidle")
    # Parts below the fold (heating time) only load once they are scrolled to.
    for part in page.locator("main [data-loading]:visible").all():
        part.scroll_into_view_if_needed()
    expect(page.locator("main [data-loading]:visible")).to_have_count(0)
    page.evaluate("window.scrollTo(0, 0)")


def _stored(live_server: LiveServer, column: str) -> object:
    with live_server.session() as session:
        return session.scalar(select(getattr(Setting, column)))


# The changed views for acceptance, before and after; the assertions live in the tests above.
SHOTS = {
    "connections": ("/app/system/verbindungen", None),
    "cluster": ("/app/system/verbund", None),
    "room-create": ("/app/uebersicht/raeume", "room-create"),
    "defaults": ("/app/heizung/regelvorgaben", None),
    "location": ("/app/heizung/sonne", None),
    "week-plan": ("/app/zeit/wochenplaene?zone={zone_bad}", None),
    "operations": ("/app/system/betrieb", None),
    "device-map": ("/app/geraete/karte", None),
    "plant": ("/app/geraete/anlagenbild", None),
    "modes": ("/app/heizung/modi", None),
    "emergency": ("/app/heizung/notbetrieb", None),
    "account": ("/app/konto", None),
    "room": ("/app/raeume/{zone_bad}", None),
    "help": ("/app/hilfe", None),
    "controllers": ("/app/geraete/bediengeraete", None),
}


@pytest.mark.skipif(not os.environ.get("HIG_SHOTS"), reason="set HIG_SHOTS to a directory")
@pytest.mark.parametrize("scheme", ["light", "dark"])
@pytest.mark.parametrize("size", list(SIZES))
def test_capture_proposals(
    browser: Browser, live_server: LiveServer, demo: dict, size: str, scheme: str
) -> None:
    out = Path(os.environ["HIG_SHOTS"])
    out.mkdir(parents=True, exist_ok=True)
    context, page = _open(browser, live_server, size, scheme)
    for name, (path, button) in SHOTS.items():
        _go(page, path.format_map(demo))
        if button:
            page.get_by_test_id(button).click()
            expect(page.get_by_role("dialog").locator("form")).to_be_visible()
        page.wait_for_timeout(600)
        page.screenshot(path=out / f"{name}-{size}-{scheme}.png", full_page=not button)
    context.close()


def _viewport_shot(page: Page, name: str, scheme: str) -> None:
    """One phone screen for acceptance; the assertions around it run with or without pictures."""
    out = os.environ.get("HIG_SHOTS")
    if out:
        Path(out).mkdir(parents=True, exist_ok=True)
        page.wait_for_timeout(600)
        page.screenshot(path=Path(out) / f"accept-{name}-{scheme}.png")


def _bring_up(page: Page, target: Locator) -> None:
    """Scrolls so that `target` starts just below the sticky header."""
    target.evaluate("e => window.scrollTo(0, e.getBoundingClientRect().top + scrollY - 90)")


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_acceptance_apple_home_off(
    browser: Browser, live_server: LiveServer, demo: dict, scheme: str
) -> None:
    context, page = _open(browser, live_server, scheme=scheme)
    _go(page, "/app/system/verbindungen")
    section = page.get_by_test_id("matter")
    expect(section.get_by_text("Zur Anleitung")).to_be_visible()
    expect(section.get_by_test_id("matter-guide")).to_have_count(0)
    expect(section.get_by_role("button", name="Status neu laden")).to_have_count(0)
    expect(page.locator("main").get_by_text("unscharf", exact=False)).to_have_count(0)
    expect(page.locator("main").get_by_text("Trockenlauf", exact=False)).to_have_count(0)
    _bring_up(page, section)
    _viewport_shot(page, "apple-home-off", scheme)
    context.close()


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_acceptance_emergency_room(
    browser: Browser, live_server: LiveServer, demo: dict, scheme: str
) -> None:
    context, page = _open(browser, live_server, scheme=scheme)
    _go(page, "/app/system/betrieb")
    room = page.locator("[data-testid^=emergency-]").filter(has_text="Takt-Phase").first
    expect(room).to_contain_text("Minuten an")
    decisions = page.get_by_test_id("decisions")
    expect(decisions).not_to_contain_text(re.compile(r"\d s (an|aus)\b|\d s\b|Trockenlauf"))
    expect(decisions).not_to_contain_text(re.compile(r"\d\.\d+ K"))
    _bring_up(page, room)
    _viewport_shot(page, "emergency-room", scheme)
    context.close()


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_acceptance_help_entry(
    browser: Browser, live_server: LiveServer, demo: dict, scheme: str
) -> None:
    context, page = _open(browser, live_server, scheme=scheme)
    _go(page, "/app/hilfe")
    page.locator("#glossary-search").fill("Rhythmus")
    main = page.locator("main")
    expect(main.get_by_role("heading", name="Fester Rhythmus")).to_be_visible()
    expect(main.get_by_text("Festtakt", exact=False)).to_have_count(0)
    expect(main).not_to_contain_text(re.compile("Sekunden Ein"))
    _bring_up(page, main.get_by_role("heading", name="Fester Rhythmus"))
    _viewport_shot(page, "help-entry", scheme)
    context.close()


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_acceptance_tablet_error_has_no_number(
    browser: Browser, live_server: LiveServer, demo: dict, scheme: str
) -> None:
    with live_server.session() as session:
        admin = session.scalar(select(User).where(User.username == live_server.admin_username))
        assert admin is not None
        _token, plaintext = issue_kiosk_token(
            session,
            admin,
            f"Abnahme-{scheme}",
            [demo["zone_bad"]],
            control_allowed=True,
            expires_at=None,
        )
        session.commit()
    width, height = SIZES["phone"]
    context = browser.new_context(
        base_url=live_server.base_url,
        viewport={"width": width, "height": height},
        color_scheme=scheme,
    )
    page = context.new_page()
    page.goto(f"/kiosk/{plaintext}")
    page.goto("/app/kiosk?ansicht=tafel")
    warmer = page.get_by_role("button", name=re.compile("um 0,5 Grad anheben"))
    expect(warmer).to_be_visible()
    page.route(
        "**/kiosk-api/**",
        lambda route: (
            route.continue_()
            if route.request.method == "GET"
            else route.fulfill(status=500, content_type="application/json", body="{}")
        ),
    )
    warmer.click()
    alert = page.get_by_role("alert")
    expect(alert).to_contain_text("hat nicht geklappt")
    expect(alert).not_to_contain_text("500")
    alert.evaluate("e => e.scrollIntoView({block: 'center'})")
    _viewport_shot(page, "tablet-error", scheme)
    context.close()


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_acceptance_new_time_dialog(
    browser: Browser, live_server: LiveServer, demo: dict, scheme: str
) -> None:
    context, page = _open(browser, live_server, scheme=scheme)
    _go(page, f"/app/zeit/wochenplaene?zone={demo['zone_bad']}")
    page.get_by_role("button", name="Neue Zeit anlegen").click()
    expect(page.get_by_role("dialog")).to_be_visible()
    _viewport_shot(page, "new-time", scheme)
    context.close()


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_acceptance_setup(browser: Browser, live_server: LiveServer, scheme: str) -> None:
    width, height = SIZES["phone"]
    context = browser.new_context(
        base_url=live_server.base_url,
        viewport={"width": width, "height": height},
        locale="de-DE",
        color_scheme=scheme,
    )
    page = context.new_page()
    # The test server is already set up; only the "is it open" answer is replaced.
    page.route("**/ui-api/setup", lambda route: route.fulfill(json={"open": True}))
    page.goto("/app/setup")
    expect(page.get_by_role("button", name="Einrichtung abschließen")).to_be_visible()
    _viewport_shot(page, "setup", scheme)
    if os.environ.get("HIG_SHOTS"):
        out = Path(os.environ["HIG_SHOTS"]) / f"accept-setup-full-{scheme}.png"
        page.screenshot(path=out, full_page=True)
    context.close()


def test_durations_switch_and_time_zone_are_saved(page: Page, live_server: LiveServer) -> None:
    _go(page, "/app/heizung/regelvorgaben")
    field = page.locator("#rv-default_min_on_seconds")
    unit = page.locator("#rv-default_min_on_seconds-unit")
    expect(page.get_by_text("(Sekunden)")).to_have_count(0)
    unit.select_option("minutes")
    field.fill("10")
    zone = page.locator("#rv-timezone")
    expect(zone.locator("option:checked")).to_have_text("Deutschland (Berlin)")
    zone.select_option("Europe/Vienna")
    switch = page.get_by_role(
        "switch", name="Sollwertrad: Übersteuerung endet an der nächsten Schaltung"
    )
    was = switch.get_attribute("aria-checked")
    switch.click()
    page.get_by_role("button", name="Regelvorgaben speichern").click()
    expect(page.get_by_text("Regelvorgaben gespeichert.")).to_be_visible()
    assert _stored(live_server, "default_min_on_seconds") == 600
    assert _stored(live_server, "timezone") == "Europe/Vienna"
    until = 0 if was == "true" else 1
    assert _stored(live_server, "temporary_setpoint_until_next_switch") == until
    page.reload()
    expect(field).to_have_value("10")
    expect(unit).to_have_value("minutes")


def test_duration_out_of_range_is_explained_in_units(page: Page) -> None:
    _go(page, "/app/heizung/regelvorgaben")
    page.locator("#rv-default_min_on_seconds-unit").select_option("seconds")
    page.locator("#rv-default_min_on_seconds").fill("1")
    page.get_by_role("button", name="Regelvorgaben speichern").click()
    expect(page.locator("#rv-default_min_on_seconds-error")).to_contain_text("30 Sekunden bis")


def test_device_location_fills_both_fields(
    browser: Browser, live_server: LiveServer, demo: dict
) -> None:
    context, page = _open(
        browser,
        live_server,
        permissions=["geolocation"],
        geolocation={"latitude": 48.20849, "longitude": 16.37208},
    )
    _go(page, "/app/heizung/sonne")
    page.get_by_role("button", name="Standort dieses Geräts übernehmen").click()
    expect(page.locator("#solar-latitude")).to_have_value("48,21")
    expect(page.locator("#solar-longitude")).to_have_value("16,37")
    expect(page.get_by_text("Er gilt erst nach „Aktivierung speichern“.")).to_be_visible()
    context.close()


def test_refused_location_says_what_to_do(page: Page) -> None:
    _go(page, "/app/heizung/sonne")
    page.get_by_role("button", name="Standort dieses Geräts übernehmen").click()
    expect(page.get_by_text("Bitte Breiten- und Längengrad eintragen.")).to_be_visible()


def test_new_room_needs_only_its_name(page: Page, live_server: LiveServer) -> None:
    _go(page, "/app/uebersicht/raeume")
    page.get_by_test_id("room-create").click()
    dialog = page.get_by_role("dialog")
    expect(dialog.get_by_label("Technischer Name")).to_have_count(0)
    dialog.get_by_label("Anzeigename").fill("Gäste-WC")
    dialog.get_by_role("button", name="Raum anlegen").click()
    expect(dialog).to_have_count(0)
    with live_server.session() as session:
        assert session.scalar(select(Zone.name).where(Zone.display_name == "Gäste-WC")) == (
            "gaeste-wc"
        )


def test_system_names_are_gone_or_folded_away(page: Page) -> None:
    _go(page, "/app/system/verbindungen")
    main = page.locator("main")
    # The Matter section below keeps its variable: it is the instruction for switching it on.
    cards = main.get_by_test_id("interfaces")
    expect(cards.get_by_text("THERMOCTL_", exact=False).locator("visible=true")).to_have_count(0)
    expect(cards.get_by_test_id("interface-matter")).to_have_count(0)
    homebridge = main.get_by_test_id("homebridge")
    expect(homebridge.locator("pre").first).not_to_be_visible()
    homebridge.get_by_text("Für Homebridge (Fachleute)").click()
    expect(homebridge.get_by_text("mqtt-thing")).to_be_visible()
    _go(page, "/app/system/verbund")
    expect(page.get_by_test_id("cluster-id")).not_to_be_visible()
    page.get_by_text("Technische Angaben").click()
    expect(page.get_by_test_id("cluster-id")).to_be_visible()


def test_week_plan_offers_one_way_to_add_a_time(page: Page, demo: dict) -> None:
    _go(page, f"/app/zeit/wochenplaene?zone={demo['zone_bad']}")
    expect(page.get_by_role("button", name="Neue Zeit anlegen")).to_be_visible()
    expect(page.get_by_role("heading", name="zwei Zeiten")).to_have_count(0)


def test_operations_states_are_told_in_everyday_words(page: Page) -> None:
    _go(page, "/app/system/betrieb")
    main = page.locator("main")
    for title in ("Regelung eingeschaltet", "Befehle an die Geräte", "Führende Anlage"):
        expect(main.get_by_text(title).first).to_be_visible()
    expect(main.get_by_text("Trockenlauf", exact=False)).to_have_count(0)


def test_phone_opens_the_device_list_first_and_nothing_connects_there(page: Page) -> None:
    _go(page, "/app/geraete/karte")
    expect(page.get_by_role("button", name="Liste", exact=True)).to_have_attribute(
        "aria-pressed", "true"
    )
    expect(page.get_by_role("button", name="Trennen")).to_have_count(0)
    expect(page.get_by_role("button", name="Prüfen und verbinden")).to_have_count(0)
    page.get_by_role("button", name="Karte", exact=True).click()
    expect(page.get_by_test_id("map-status")).to_contain_text("Nur zum Ansehen")
    _go(page, "/app/geraete/anlagenbild")
    expect(page.get_by_role("link", name="Zuordnung ändern")).to_have_count(0)


def test_desktop_opens_the_map(browser: Browser, live_server: LiveServer, demo: dict) -> None:
    context, page = _open(browser, live_server, "desk")
    _go(page, "/app/geraete/karte")
    expect(page.get_by_test_id("map-surface")).to_be_visible()
    context.close()


def test_account_and_room_keep_one_way_each(page: Page, demo: dict) -> None:
    _go(page, "/app/konto")
    main = page.locator("main")
    expect(main.get_by_role("button", name="Abmelden")).to_have_count(0)
    expect(main.get_by_role("button", name="Problem melden")).to_have_count(0)
    _go(page, f"/app/raeume/{demo['zone_bad']}")
    expect(main.get_by_role("link", name="Verlauf", exact=True)).to_have_count(0)


def test_values_carry_units_and_modes_need_no_code(page: Page, live_server: LiveServer) -> None:
    _go(page, "/app/heizung/notbetrieb")
    expect(page.locator("main").get_by_text("(Sekunden)")).to_have_count(0)
    expect(page.locator("main select:has(option[value=minutes])").first).to_be_visible()
    _go(page, "/app/heizung/modi")
    expect(page.get_by_text("Kürzel")).to_have_count(0)


def test_help_and_controllers_name_places_not_files(page: Page) -> None:
    _go(page, "/app/hilfe")
    expect(page.locator("main").get_by_text("docs/", exact=False)).to_have_count(0)
    _go(page, "/app/geraete/bediengeraete")
    expect(page.locator("main")).to_contain_text("Geräte & Zuordnung")
