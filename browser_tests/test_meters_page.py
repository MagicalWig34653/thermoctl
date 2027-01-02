"""The page "meters" end to end (card D9336213): a real Mosquitto with the shipped ACL, a
stand-in for the radio board, the running application and a real browser.

A person adopts, names, moves, replaces and removes water meters and sets the defaults.
All numbers and values are invented. With `METER_SHOTS=<folder>` the views for the review
are written there (phone and desk, light and dark).
"""

from __future__ import annotations

import os
import re
from collections.abc import Iterator
from pathlib import Path

import pytest
from paho.mqtt import publish
from playwright.sync_api import Browser, Page, expect
from sqlalchemy import select

from browser_tests.live_server import LiveServer, _live_server
from tests.helpers import create_zone
from tests.test_meter_radio import config, values
from tests.test_meter_radio_e2e import broker  # noqa: F401 - fixture
from thermoctl.db.models.identity import GroupPermission, User, UserAccessGroup
from thermoctl.db.models.lookup import Permission
from tools.screenshots import _login

pytestmark = pytest.mark.browser

COLD, HOT, NEIGHBOUR, SUCCESSOR = "99999901", "99999902", "99999909", "99999903"
SIZES = {"phone": (390, 844), "tablet": (820, 1180), "desk": (1280, 900)}


@pytest.fixture(scope="module")
def server(broker: int) -> Iterator[LiveServer]:  # noqa: F811
    yield from _live_server(
        "",
        extra_env={
            "THERMOCTL_MQTT_ENABLED": "true",
            "THERMOCTL_MQTT_HOST": "127.0.0.1",
            "THERMOCTL_MQTT_PORT": str(broker),
            "THERMOCTL_MQTT_USERNAME": "thermoctl",
            "THERMOCTL_MQTT_PASSWORD": "test-only",
        },
    )


def board(port: int, *messages: tuple[str, bytes]) -> None:
    """Publishes as the firmware does: retained, QoS 1, under the board's own account."""
    publish.multiple(
        [(topic, payload, 1, True) for topic, payload in messages],
        hostname="127.0.0.1",
        port=port,
        auth={"username": "zaehlerfunk", "password": "test-only"},
    )


def announce(port: int, number: str, kind: str, total: str) -> None:
    # Announcement first; the first live value after it may be a repeated one.
    board(port, config(number, kind), values(number, total=total), values(number, total=total))


def shots(browser: Browser, server: LiveServer, page: Page, name: str, dialog: str = "") -> None:
    folder = os.environ.get("METER_SHOTS")
    if not folder:
        return
    Path(folder).mkdir(parents=True, exist_ok=True)
    state = page.context.storage_state()
    for size, (width, height) in SIZES.items():
        for scheme in ("light", "dark"):
            context = browser.new_context(
                base_url=server.base_url, viewport={"width": width, "height": height},
                locale="de-DE", color_scheme=scheme, reduced_motion="reduce",
                storage_state=state, device_scale_factor=2 if size == "phone" else 1,
            )
            view = context.new_page()
            view.goto("/app/geraete/zaehler")
            expect(view.get_by_test_id("meter-settings")).to_be_visible()
            if dialog:
                view.get_by_role("button", name=dialog).first.click()
                expect(view.get_by_role("dialog")).to_be_visible()
            view.evaluate("document.fonts.ready")
            view.wait_for_timeout(300)
            overflow = view.evaluate("document.documentElement.scrollWidth - window.innerWidth")
            assert overflow <= 0, f"{name} {size}: horizontal overflow {overflow}px"
            view.screenshot(path=f"{folder}/{name}-{size}-{scheme}.png", full_page=not dialog)
            context.close()


def grant_consumption(server: LiveServer) -> None:
    with server.session() as session:
        group_id = session.scalar(
            select(UserAccessGroup.access_group_id)
            .join(User, User.id == UserAccessGroup.user_id)
            .where(User.username == server.admin_username)
        )
        permission = session.scalar(select(Permission.id).where(Permission.code == "meter.read"))
        session.add(GroupPermission(access_group_id=group_id, permission_id=permission))
        session.commit()


def test_a_person_manages_water_meters(
    browser: Browser, server: LiveServer, broker: int  # noqa: F811
) -> None:
    with server.session() as session:
        create_zone(session, "Bad")
        session.commit()
    context = browser.new_context(
        base_url=server.base_url, viewport={"width": 1280, "height": 900}, locale="de-DE"
    )
    page = context.new_page()
    _login(page, server.admin_username, server.admin_password)

    # The way a person gets there: "Geräte", then "Zähler".
    page.goto("/app/geraete")
    page.get_by_role("main").get_by_role("link", name=re.compile("^Zähler")).click()
    expect(page.get_by_role("heading", level=1, name="Zähler")).to_be_visible()
    expect(page.get_by_test_id("connect-guide")).to_be_visible()
    expect(page.get_by_test_id("readers")).to_contain_text("Noch niemand darf")
    shots(browser, server, page, "1-not-connected")

    board(broker, ("zaehlerfunk/status", b"online"))
    expect(page.get_by_test_id("empty-guide")).to_be_visible(timeout=30_000)
    shots(browser, server, page, "2-no-meter")

    announce(broker, COLD, "Kaltwasser", "184.512")
    announce(broker, HOT, "Warmwasser", "76.308")
    announce(broker, NEIGHBOUR, "Kaltwasser", "12.000")
    found = page.get_by_test_id("found-meter")
    expect(found).to_have_count(3, timeout=30_000)
    shots(browser, server, page, "3-found")

    # Not adopting hides the meter.
    found.filter(has_text=NEIGHBOUR).get_by_role("button", name="Nicht übernehmen").click()
    expect(found).to_have_count(2)

    for number, name, room in ((COLD, "Kaltwasser Bad", "Bad"), (HOT, "Warmwasser", "")):
        found.filter(has_text=number).get_by_role("button", name="Zähler übernehmen").click()
        dialog = page.get_by_role("dialog")
        dialog.get_by_label("Name").fill(name)
        if room:
            dialog.get_by_label("Raum").select_option(label=room)
        dialog.get_by_role("button", name="Übernehmen", exact=True).click()
        expect(dialog).to_have_count(0)

    points = page.get_by_test_id("meter-point")
    expect(points).to_have_count(2)
    cold = points.filter(has_text=COLD)
    expect(cold.get_by_test_id("reading-hidden")).to_be_visible()
    expect(cold.get_by_test_id("reception")).to_have_text("Noch kein neuer Wert")
    shots(browser, server, page, "4-without-right")

    grant_consumption(server)
    board(broker, values(COLD, total="184.530"), values(HOT, total="76.308"))
    page.reload()
    expect(cold.get_by_test_id("reading")).to_have_text("184,530 m³", timeout=30_000)
    expect(cold.get_by_test_id("reception")).to_contain_text("Empfang gut")
    shots(browser, server, page, "5-meters")

    # Rename, then move into a room and back out.
    warm = points.filter(has_text=HOT)
    warm.get_by_role("button", name="Umbenennen").click()
    page.get_by_role("dialog").get_by_label("Name").fill("Warmwasser Küche")
    page.get_by_role("dialog").get_by_role("button", name="Speichern").click()
    expect(warm.get_by_role("heading", name="Warmwasser Küche")).to_be_visible()
    warm.get_by_label("Raum").select_option(label="Bad")
    expect(warm.get_by_text("Raum gespeichert.")).to_be_visible()

    # Replacement: the new meter has to be found first.
    cold.get_by_role("button", name="Zähler wurde getauscht").click()
    expect(page.get_by_role("dialog")).to_contain_text("noch nicht gefunden")
    page.get_by_role("dialog").get_by_role("button", name="Abbrechen").click()
    announce(broker, SUCCESSOR, "Kaltwasser", "0.125")
    expect(found).to_have_count(1, timeout=30_000)
    shots(browser, server, page, "6-replace", dialog="Zähler wurde getauscht")
    cold.get_by_role("button", name="Zähler wurde getauscht").click()
    dialog = page.get_by_role("dialog")
    expect(dialog.get_by_label("Letzter Stand alter Zähler")).to_have_value("184,530")
    dialog.get_by_label("Letzter Stand alter Zähler").fill("1")
    dialog.get_by_role("button", name="Tausch speichern").click()
    expect(dialog.get_by_role("alert")).to_be_visible()
    shots_folder = os.environ.get("METER_SHOTS")
    if shots_folder:
        page.screenshot(path=f"{shots_folder}/7-error-desk-light.png")
    dialog.get_by_label("Letzter Stand alter Zähler").fill("184,600")
    dialog.get_by_label("Erster Stand neuer Zähler").fill("0")
    dialog.get_by_role("button", name="Tausch speichern").click()
    expect(dialog).to_have_count(0)
    replaced = points.filter(has_text=SUCCESSOR)
    expect(replaced).to_have_count(1)
    expect(replaced.get_by_test_id("reading")).to_have_text("0,000 m³")

    # Defaults.
    settings = page.get_by_test_id("meter-settings")
    settings.get_by_label("Hinweis nach").select_option("12")
    settings.get_by_label("Stichtag: Monat").select_option(label="Juni")
    settings.get_by_label("Stichtag: Tag").select_option("30")
    settings.get_by_label("Tageswerte behalten").select_option("1825")
    settings.get_by_role("switch").click()
    settings.get_by_role("button", name="Vorgaben speichern").click()
    expect(settings.get_by_text("Vorgaben gespeichert.")).to_be_visible()
    page.reload()
    expect(settings.get_by_label("Stichtag: Monat")).to_have_value("6")
    expect(settings.get_by_label("Tageswerte behalten")).to_have_value("1825")
    expect(settings.get_by_role("switch")).not_to_be_checked()

    # Remove: keep the values, then delete them too.
    warm.get_by_role("button", name="Entfernen").click()
    page.get_by_role("dialog").get_by_role("button", name="Entfernen").click()
    gone = points.filter(has_text="Werte behalten")
    expect(gone).to_have_count(1)
    shots(browser, server, page, "8-removed", dialog="Werte löschen")
    gone.get_by_role("button", name="Werte löschen").click()
    page.get_by_role("dialog").get_by_role("button", name="Endgültig löschen").click()
    expect(points).to_have_count(1)
    context.close()


def test_loading_and_failure_are_said_in_words(browser: Browser, server: LiveServer) -> None:
    """Every size and colour scheme; the placeholders are stacked like the finished page."""
    login = browser.new_context(base_url=server.base_url, locale="de-DE")
    _login(login.new_page(), server.admin_username, server.admin_password)
    state = login.storage_state()
    login.close()
    folder = os.environ.get("METER_SHOTS")
    if folder:
        Path(folder).mkdir(parents=True, exist_ok=True)
    for size, (width, height) in SIZES.items():
        for scheme in ("light", "dark"):
            context = browser.new_context(
                base_url=server.base_url, viewport={"width": width, "height": height},
                locale="de-DE", color_scheme=scheme, reduced_motion="reduce",
                storage_state=state, device_scale_factor=2 if size == "phone" else 1,
            )
            page = context.new_page()
            held: list = []
            page.route("**/ui-api/meters", lambda route: held.append(route))  # noqa: B023
            page.goto("/app/geraete/zaehler")
            cards = page.get_by_test_id("loading-cards").locator("li")
            expect(cards.first).to_be_visible()
            boxes = [card.bounding_box() for card in cards.all()]
            assert len({(box["x"], box["width"]) for box in boxes}) == 1, f"{size}: {boxes}"
            if folder:
                page.screenshot(path=f"{folder}/9-loading-{size}-{scheme}.png")
            page.wait_for_timeout(200)
            held.pop().fulfill(status=500, body="")
            expect(page.get_by_test_id("error-state")).to_be_visible()
            if folder:
                page.screenshot(path=f"{folder}/10-load-error-{size}-{scheme}.png")
            page.unroute("**/ui-api/meters")
            page.get_by_role("button", name="Erneut versuchen").click()
            expect(page.get_by_test_id("meter-settings")).to_be_visible()
            context.close()
