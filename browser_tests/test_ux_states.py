"""UX-Prüfung 2026-12-05, U14/U16/U20/U22: Leer-, Lade- und Fehlerzustand mit nächstem Schritt."""

from __future__ import annotations

import os
import re
import sqlite3
import time
from collections.abc import Iterator
from contextlib import closing

import pytest
from playwright.sync_api import Browser, Page, Request, Route, expect
from sqlalchemy import delete, select

from browser_tests.conftest import LiveServer
from browser_tests.live_server import _live_server
from browser_tests.seed import (
    create_login_user,
    create_schedule_zone,
    create_temperature_device,
)
from thermoctl.db.models.identity import GroupPermission, UserAccessGroup

READER_PASSWORD = "Klein-Kennwort-123"  # noqa: S105 -- ephemeral local database only

pytestmark = pytest.mark.browser


@pytest.fixture(scope="module")
def empty_server() -> Iterator[LiveServer]:
    """Eine frische Anlage ohne einen einzigen Raum."""
    generator = _live_server("")
    server = next(generator)
    try:
        yield server
    finally:
        next(generator, None)


@pytest.fixture
def empty_page(browser: Browser, empty_server: LiveServer) -> Iterator[Page]:
    context = browser.new_context(base_url=empty_server.base_url)
    page = context.new_page()
    page.goto("/app/login")
    page.get_by_label("Benutzername").fill(empty_server.admin_username)
    page.get_by_label("Passwort", exact=True).fill(empty_server.admin_password)
    page.get_by_role("button", name="Anmelden", exact=True).click()
    page.wait_for_url(lambda url: "/login" not in url)
    yield page
    context.close()


def test_empty_plant_weekly_plans_name_the_next_step(empty_page: Page) -> None:
    empty_page.goto("/app/zeit/wochenplaene")
    state = empty_page.get_by_test_id("empty-state")
    expect(state.get_by_role("heading", name="Noch kein Raum eingerichtet")).to_be_visible()
    expect(state).to_contain_text("Ein Wochenplan gehört zu einem Raum")
    expect(state).not_to_contain_text("Keine Räume sichtbar")
    state.get_by_role("link", name="Ersten Raum anlegen").click()
    expect(empty_page).to_have_url(re.compile(r"/app/uebersicht/raeume\?neu=1$"))


def test_empty_plant_history_does_not_blame_the_account(empty_page: Page) -> None:
    empty_page.goto("/app/auswertung/verlauf")
    state = empty_page.get_by_test_id("empty-state")
    expect(state.get_by_role("heading", name="Noch kein Raum eingerichtet")).to_be_visible()
    expect(state).not_to_contain_text("Für dein Konto")
    expect(state.get_by_role("link", name="Ersten Raum anlegen")).to_be_visible()


def test_loading_state_has_a_page_frame(page: Page, live_server: LiveServer) -> None:
    release: list[Route] = []
    page.route("**/ui-api/bootstrap", lambda route: release.append(route))
    page.goto("/app/")
    frame = page.get_by_test_id("loading-frame")
    expect(frame).to_be_visible()
    expect(frame.get_by_role("banner")).to_contain_text("thermoctl")
    expect(frame.get_by_role("status")).to_have_text("Wird geladen …")
    assert frame.bounding_box() is not None
    release[0].continue_()
    expect(frame).to_have_count(0)


@pytest.mark.parametrize(
    ("path", "api"),
    [("/app/geraete/liste", "**/ui-api/devices"), ("/app/geraete/anlagenbild", "**/ui-api/plant")],
)
def test_server_error_on_devices_is_german_and_retryable(
    admin_page: Page, path: str, api: str
) -> None:
    admin_page.route(
        api,
        lambda route: route.fulfill(
            status=500, content_type="text/plain", body="Internal Server Error"
        ),
    )
    admin_page.goto(path)
    state = admin_page.get_by_test_id("error-state")
    expect(state).to_contain_text("noch einmal")
    expect(state).to_contain_text("Person, die die Anlage betreut")
    expect(state).not_to_contain_text("Internal Server Error")
    admin_page.unroute(api)
    state.get_by_role("button", name="Erneut versuchen").click()
    expect(admin_page.get_by_test_id("error-state")).to_have_count(0)
    expect(admin_page.get_by_role("heading", level=1)).to_be_visible()


def test_client_error_without_json_is_german(admin_page: Page) -> None:
    """Auch ein 404 von Proxy oder Server ohne eigene Meldung ist deutsch."""
    admin_page.route(
        "**/ui-api/plant",
        lambda route: route.fulfill(status=404, content_type="text/plain", body="Not Found"),
    )
    admin_page.goto("/app/geraete/anlagenbild")
    state = admin_page.get_by_test_id("error-state")
    expect(state).to_contain_text("gibt es auf dem Server nicht")
    expect(state).not_to_contain_text("Not Found")
    expect(state).not_to_contain_text("HTTP 404")
    expect(state.get_by_role("button", name="Erneut versuchen")).to_be_visible()


def test_operations_page_loading_and_error_use_the_shared_blocks(admin_page: Page) -> None:
    held: list[Route] = []
    admin_page.route("**/ui-api/settings", lambda route: held.append(route))
    admin_page.goto("/app/heizung/regelvorgaben")
    expect(admin_page.get_by_role("status").filter(has_text="Wird geladen …")).to_be_visible()
    expect(admin_page.get_by_text("Lade …")).to_have_count(0)
    held[0].fulfill(status=500, content_type="text/plain", body="Internal Server Error")
    state = admin_page.get_by_test_id("error-state")
    expect(state).to_contain_text("Auf dem Server ist etwas schiefgegangen")
    expect(admin_page.get_by_role("button", name="Erneut laden")).to_have_count(0)
    admin_page.unroute("**/ui-api/settings")
    state.get_by_role("button", name="Erneut versuchen").click()
    expect(admin_page.get_by_test_id("error-state")).to_have_count(0)
    # Bis zum gefüllten Formular warten: Es erschien einmal vor seinen Werten und warf dabei
    # eine Ausnahme, die nur auffiel, wenn die Antwort vor dem Testende kam.
    expect(admin_page.get_by_label("Zeitzone der Anlage")).to_have_value("Europe/Berlin")


def test_cluster_error_offers_the_retry_it_asks_for(admin_page: Page) -> None:
    admin_page.route(
        "**/ui-api/operation",
        lambda route: route.fulfill(
            status=500, content_type="application/json", body='{"detail":"Internal Server Error"}'
        ),
    )
    admin_page.goto("/app/system/verbund")
    state = admin_page.get_by_test_id("error-state")
    expect(state).to_contain_text("gleich noch einmal")
    admin_page.unroute("**/ui-api/operation")
    state.get_by_role("button", name="Erneut versuchen").click()
    expect(admin_page.get_by_test_id("cluster")).to_be_visible()


def test_empty_plant_without_room_list_claims_nothing(empty_page: Page) -> None:
    def without_room_list(route: Route) -> None:
        response = route.fetch()
        body = response.json()
        body["navigation"] = [i for i in body["navigation"] if i["path"] != "/zones"]
        route.fulfill(response=response, json=body)

    empty_page.route("**/ui-api/bootstrap", without_room_list)
    empty_page.goto("/app/zeit/wochenplaene")
    state = empty_page.get_by_test_id("empty-state")
    heading = state.get_by_role("heading", name="Noch kein Raum für dein Konto sichtbar")
    expect(heading).to_be_visible()
    expect(state).to_contain_text("Person, die die Anlage verwaltet")
    expect(state.get_by_role("link")).to_have_count(0)


def test_first_room_button_ends_in_the_create_dialog(empty_page: Page) -> None:
    empty_page.goto("/app/zeit/wochenplaene")
    empty_page.get_by_role("link", name="Ersten Raum anlegen").click()
    dialog = empty_page.get_by_role("dialog")
    expect(dialog.get_by_role("heading", name="Raum anlegen")).to_be_visible()
    old = "Es gibt noch keine Räume, die du sehen darfst."
    expect(empty_page.get_by_text(old)).to_have_count(0)


@pytest.fixture
def reader_page(browser: Browser, empty_server: LiveServer) -> Iterator[Page]:
    """Ein Konto, das Räume sehen, aber keine anlegen darf (zone.read ohne zone.manage)."""
    with empty_server.session() as session:
        create_login_user(session, "nur-lesen", READER_PASSWORD, [("zone.read", None)])
        session.commit()
    context = browser.new_context(base_url=empty_server.base_url)
    page = context.new_page()
    page.goto("/app/login")
    page.get_by_label("Benutzername").fill("nur-lesen")
    page.get_by_label("Passwort", exact=True).fill(READER_PASSWORD)
    page.get_by_role("button", name="Anmelden", exact=True).click()
    page.wait_for_url(lambda url: "/login" not in url)
    yield page
    context.close()


def test_account_without_create_right_gets_no_create_prompt(reader_page: Page) -> None:
    reader_page.goto("/app/zeit/wochenplaene")
    state = reader_page.get_by_test_id("empty-state")
    expect(
        state.get_by_role("heading", name="Noch kein Raum für dein Konto sichtbar")
    ).to_be_visible()
    expect(state).to_contain_text("Person, die die Anlage verwaltet")
    expect(state.get_by_role("link")).to_have_count(0)
    reader_page.goto("/app/uebersicht/raeume?neu=1")
    expect(reader_page.get_by_role("heading", level=1, name="Räume")).to_be_visible()
    expect(reader_page.get_by_role("dialog")).to_have_count(0)
    expect(reader_page.get_by_role("button", name="Raum anlegen")).to_have_count(0)
    expect(reader_page.get_by_text("Mit „Raum anlegen“")).to_have_count(0)


def test_closing_the_auto_opened_dialog_drops_the_parameter(empty_page: Page) -> None:
    empty_page.goto("/app/uebersicht/raeume?neu=1")
    expect(empty_page.get_by_role("dialog")).to_be_visible()
    empty_page.keyboard.press("Escape")
    expect(empty_page.get_by_role("dialog")).to_have_count(0)
    expect(empty_page).to_have_url(re.compile(r"/app/uebersicht/raeume$"))
    empty_page.reload()
    expect(empty_page.get_by_role("heading", level=1, name="Räume")).to_be_visible()
    expect(empty_page.get_by_role("dialog")).to_have_count(0)


def test_room_list_error_uses_the_shared_error_block(empty_page: Page) -> None:
    empty_page.route(
        "**/ui-api/rooms",
        lambda route: route.fulfill(status=415, content_type="text/plain", body="x"),
    )
    empty_page.goto("/app/uebersicht/raeume")
    state = empty_page.get_by_test_id("error-state")
    expect(state).not_to_contain_text("Unsupported Media Type")
    empty_page.unroute("**/ui-api/rooms")
    state.get_by_role("button", name="Erneut versuchen").click()
    expect(empty_page.get_by_test_id("error-state")).to_have_count(0)


@pytest.mark.parametrize("theme", ["light", "dark"])
@pytest.mark.parametrize(("width", "height"), [(390, 844), (1280, 800)])
def test_cluster_view_loads_while_the_database_is_being_written(
    admin_page: Page, live_server: LiveServer, width: int, height: int, theme: str
) -> None:
    """U18: Ein anderer Schreiber hält die SQLite-Sperre, die Sitzung ist seit Minuten alt."""
    admin_page.set_viewport_size({"width": width, "height": height})
    admin_page.emulate_media(color_scheme=theme)  # type: ignore[arg-type]
    path = live_server.database_url.removeprefix("sqlite:///")
    with closing(sqlite3.connect(path, timeout=30, isolation_level=None)) as writer:
        writer.execute("UPDATE session SET last_seen_at = datetime('now', '-10 minutes')")
        writer.execute("BEGIN IMMEDIATE")
        try:
            with admin_page.expect_response("**/ui-api/operation") as loaded:
                admin_page.goto("/app/system/verbund")
            assert loaded.value.status == 200
            expect(admin_page.get_by_test_id("cluster")).to_be_visible()
            if shots := os.environ.get("THERMOCTL_SHOTS_DIR"):
                admin_page.screenshot(path=f"{shots}/u18-verbund-nachher-{width}-{theme}.png")
        finally:
            writer.execute("ROLLBACK")


@pytest.mark.parametrize("theme", ["light", "dark"])
@pytest.mark.parametrize(("width", "height"), [(390, 844), (1280, 800)])
def test_cluster_without_the_permission_says_whom_to_ask(
    browser: Browser, empty_server: LiveServer, width: int, height: int, theme: str
) -> None:
    """Echte 403: Das Recht wird entzogen, während die App offen ist (die Navigation ist alt)."""
    name = f"entzogen-{width}-{theme}"
    with empty_server.session() as session:
        user = create_login_user(session, name, READER_PASSWORD, [("zone.read", None)])
        user_id = user.id
        session.commit()
    context = browser.new_context(
        base_url=empty_server.base_url,
        viewport={"width": width, "height": height},
        color_scheme=theme,  # type: ignore[arg-type]
    )
    try:
        page = context.new_page()
        page.goto("/app/login")
        page.get_by_label("Benutzername").fill(name)
        page.get_by_label("Passwort", exact=True).fill(READER_PASSWORD)
        page.get_by_role("button", name="Anmelden", exact=True).click()
        page.wait_for_url(lambda url: "/login" not in url)
        expect(page.get_by_role("heading", level=1)).to_be_visible()
        with empty_server.session() as session:
            groups = select(UserAccessGroup.access_group_id).where(
                UserAccessGroup.user_id == user_id
            )
            session.execute(
                delete(GroupPermission).where(GroupPermission.access_group_id.in_(groups))
            )
            session.commit()
        with page.expect_response("**/ui-api/operation") as loaded:
            # Ein Klick im offenen Fenster: Die App wechselt die Seite, ohne neu zu laden.
            page.evaluate(
                """() => { const a = document.createElement('a');
                a.href = '/app/system/verbund'; document.body.append(a); a.click(); a.remove(); }"""
            )
        assert loaded.value.status == 403
        expect(page.get_by_test_id("error-state")).to_contain_text(
            "Dafür fehlt die Berechtigung. Bitte die Person fragen, die die Anlage verwaltet."
        )
        if shots := os.environ.get("THERMOCTL_SHOTS_DIR"):
            page.screenshot(path=f"{shots}/u18-verbund-ohne-recht-{width}-{theme}.png")
    finally:
        context.close()


@pytest.mark.parametrize(
    ("path", "api"),
    [
        ("/app/geraete/karte", "**/ui-api/devices/map"),
        ("/app/geraete/bediengeraete", "**/ui-api/controllers"),
        ("/app/geraete/zigbee", "**/ui-api/zigbee-map"),
    ],
)
def test_every_device_page_offers_the_retry(admin_page: Page, path: str, api: str) -> None:
    admin_page.route(api, lambda route: route.fulfill(status=500, body="Internal Server Error"))
    admin_page.goto(path)
    state = admin_page.get_by_test_id("error-state")
    expect(state).to_contain_text("noch einmal")
    admin_page.unroute(api)
    state.get_by_role("button", name="Erneut versuchen").click()
    expect(admin_page.get_by_test_id("error-state")).to_have_count(0)


def test_room_assignment_load_error_offers_the_retry(
    admin_page: Page, live_server: LiveServer
) -> None:
    with live_server.session() as session:
        create_schedule_zone(session, "Zuordnungsraum")
        session.commit()
    api = "**/ui-api/zones/*/devices"
    admin_page.route(api, lambda route: route.fulfill(status=500, body="Internal Server Error"))
    admin_page.goto("/app/geraete/liste")
    admin_page.get_by_role("button", name="Zuordnung je Raum").click()
    admin_page.locator("main li button[aria-pressed]").first.click()
    state = admin_page.get_by_test_id("error-state")
    expect(state).to_contain_text("noch einmal")
    admin_page.unroute(api)
    state.get_by_role("button", name="Erneut versuchen").click()
    expect(admin_page.get_by_test_id("error-state")).to_have_count(0)
    assignment = admin_page.get_by_test_id("zone-assignment")
    expect(assignment.get_by_role("heading", level=2)).to_be_visible()


def test_unreadable_answer_is_explained_without_jargon(admin_page: Page) -> None:
    admin_page.route(
        "**/ui-api/devices",
        lambda route: route.fulfill(status=200, content_type="text/html", body="<html></html>"),
    )
    admin_page.goto("/app/geraete/liste")
    state = admin_page.get_by_test_id("error-state")
    expect(state).to_contain_text("nicht lesbar")
    expect(state).not_to_contain_text("JSON")


def test_server_error_on_start_does_not_blame_the_network(page: Page) -> None:
    api = "**/ui-api/bootstrap"
    page.route(api, lambda route: route.fulfill(status=500, body="Internal Server Error"))
    page.goto("/app/")
    card = page.get_by_test_id("session-error")
    expect(card.get_by_role("heading", name="Laden nicht möglich")).to_be_visible()
    expect(card.get_by_role("alert")).to_have_text(re.compile(r"^Auf dem Server ist etwas"))
    expect(card).not_to_contain_text("Netzwerkverbindung")
    page.unroute(api)
    card.get_by_role("button", name="Erneut versuchen").click()
    expect(page.get_by_test_id("session-error")).to_have_count(0)


def test_retry_on_devices_loads_the_list(admin_page: Page, live_server: LiveServer) -> None:
    with live_server.session() as session:
        create_temperature_device(session, "Fühler Neuversuch")
        session.commit()
    api = "**/ui-api/devices"
    admin_page.route(api, lambda route: route.fulfill(status=500, body="Internal Server Error"))
    admin_page.goto("/app/geraete/liste")
    state = admin_page.get_by_test_id("error-state")
    expect(state).to_be_visible()
    expect(admin_page.get_by_text("Fühler Neuversuch")).to_have_count(0)
    admin_page.unroute(api)
    state.get_by_role("button", name="Erneut versuchen").click()
    expect(admin_page.get_by_text("Fühler Neuversuch").first).to_be_visible()


def _room(live_server: LiveServer, name: str) -> None:
    with live_server.session() as session:
        create_schedule_zone(session, name)
        session.commit()


def _open_assignment(page: Page) -> None:
    page.goto("/app/geraete/liste")
    page.get_by_role("button", name="Zuordnung je Raum").click()
    page.locator("main li button[aria-pressed]").first.click()


def test_lost_connection_while_loading_does_not_claim_an_unclear_change(
    admin_page: Page, live_server: LiveServer
) -> None:
    _room(live_server, "Netzraum")
    for api, show in (
        ("**/ui-api/controllers", lambda: admin_page.goto("/app/geraete/bediengeraete")),
        ("**/ui-api/zones/*/devices", lambda: _open_assignment(admin_page)),
    ):
        admin_page.route(api, lambda route: route.abort())
        show()
        state = admin_page.get_by_test_id("error-state")
        expect(state).to_contain_text("nicht erreichbar")
        expect(state).not_to_contain_text("Änderung")
        admin_page.unroute(api)


def test_retry_shows_that_something_happens(admin_page: Page) -> None:
    api = "**/ui-api/controllers"
    admin_page.route(api, lambda route: route.fulfill(status=500, body="x"))
    admin_page.goto("/app/geraete/bediengeraete")
    button = admin_page.get_by_role("button", name="Erneut versuchen")
    expect(button).to_be_visible()
    held: list[Route] = []  # die Antwort bleibt offen: so lange muss „Wird geladen …“ stehen
    admin_page.unroute(api)
    admin_page.route(api, lambda route: held.append(route))
    button.click()
    expect(admin_page.get_by_text("Wird geladen …")).to_be_visible()
    held[0].continue_()
    expect(admin_page.get_by_text("Wird geladen …")).to_have_count(0)


def test_single_room_data_flow_error_offers_the_retry(
    admin_page: Page, live_server: LiveServer
) -> None:
    _room(live_server, "Flussraum")
    api = re.compile(r".*/ui-api/zones/\d+/data-flow$")
    admin_page.route(api, lambda route: route.fulfill(status=500, body="x"))
    admin_page.goto("/app/geraete/karte?tab=datenfluss")
    rooms = admin_page.locator("section[aria-labelledby=flow-title] select")
    rooms.select_option(label="Flussraum")
    state = admin_page.get_by_test_id("error-state")
    expect(state).to_contain_text("noch einmal")
    admin_page.unroute(api)
    state.get_by_role("button", name="Erneut versuchen").click()
    expect(admin_page.get_by_test_id("flow-zone")).to_contain_text("Flussraum")


@pytest.mark.parametrize(
    ("tab", "api", "buttons"),
    [("karte", "**/ui-api/devices/map", 0), ("datenfluss", "**/ui-api/zones/data-flow", 0)],
)
def test_device_map_error_has_exactly_one_reload_button(
    admin_page: Page, tab: str, api: str, buttons: int
) -> None:
    admin_page.route(api, lambda route: route.fulfill(status=500, body="x"))
    admin_page.goto(f"/app/geraete/karte?tab={tab}")
    expect(admin_page.get_by_role("button", name="Erneut versuchen")).to_have_count(1)
    expect(admin_page.get_by_role("button", name="Neu laden")).to_have_count(buttons)
    # Auch der Screenreader bekommt keinen zweiten, falschen Fehlertext.
    expect(admin_page.get_by_text("Unerwarteter Fehler")).to_have_count(0)
    admin_page.unroute(api)
    admin_page.get_by_role("button", name="Erneut versuchen").click()
    expect(admin_page.get_by_test_id("error-state")).to_have_count(0)
    # Wo die Karte geladen ist, bleibt „Neu laden“ zum Auffrischen; im Datenfluss lädt es nichts.
    expect(admin_page.get_by_role("button", name="Neu laden")).to_have_count(
        1 if tab == "karte" else 0
    )


def _create_with_unreadable_answer(page: Page, name: str, via_button: bool = False) -> None:
    # Der Testserver läuft für alle Fälle weiter: jeder braucht seinen eigenen Raumnamen.
    if via_button:
        page.goto("/app/uebersicht/raeume")
        page.get_by_test_id("room-create").click()
    else:
        page.goto("/app/uebersicht/raeume?neu=1")
    dialog = page.get_by_role("dialog")
    dialog.get_by_label("Anzeigename").fill(name)
    dialog.get_by_label("Technischer Name").fill(name.lower())
    dialog.get_by_role("button", name="Raum anlegen").click()


def _create_with_unreadable_answer_here(page: Page, name: str) -> None:
    page.get_by_test_id("room-create").click()
    dialog = page.get_by_role("dialog")
    dialog.get_by_label("Anzeigename").fill(name)
    dialog.get_by_label("Technischer Name").fill(name.lower())
    dialog.get_by_role("button", name="Raum anlegen").click()


def _unreadable(route: Route) -> None:
    if route.request.method == "GET":
        route.continue_()
    else:
        route.fetch()  # Der Server führt die Änderung aus, nur die Antwort geht verloren.
        route.fulfill(status=200, content_type="text/html", body="<html></html>")


def test_unreadable_answer_after_creating_shows_the_reread_room_list(admin_page: Page) -> None:
    admin_page.route("**/ui-api/**", _unreadable)
    _create_with_unreadable_answer(admin_page, "Neuraum")
    expect(admin_page.get_by_role("dialog")).to_have_count(0)
    expect(admin_page.get_by_text("Steht der Raum unten, ist er angelegt")).to_be_visible()
    expect(admin_page.get_by_role("main").get_by_text("Neuraum", exact=True)).to_be_visible()


def test_unreadable_answer_after_editing_closes_and_rereads(admin_page: Page) -> None:
    _create_with_unreadable_answer(admin_page, "Altraum")
    admin_page.get_by_role("button", name="Raum Altraum bearbeiten").click()
    dialog = admin_page.get_by_role("dialog")
    dialog.get_by_label("Anzeigename").fill("Umbenannt")
    admin_page.route("**/ui-api/**", _unreadable)
    dialog.get_by_role("button", name="Speichern").click()
    expect(admin_page.get_by_role("dialog")).to_have_count(0)
    expect(admin_page.get_by_text("hat der Server nicht bestätigt")).to_be_visible()
    expect(admin_page.get_by_role("main").get_by_text("Umbenannt", exact=True)).to_be_visible()


def test_unreadable_answer_after_editing_on_the_room_page_rereads_it(admin_page: Page) -> None:
    _create_with_unreadable_answer(admin_page, "Seitenraum")
    admin_page.get_by_role("main").get_by_role("link", name="Seitenraum").click()
    admin_page.get_by_test_id("room-edit").click()
    dialog = admin_page.get_by_role("dialog")
    dialog.get_by_label("Anzeigename").fill("Seitenraum neu")
    admin_page.route("**/ui-api/**", _unreadable)
    dialog.get_by_role("button", name="Speichern").click()
    expect(admin_page.get_by_role("dialog")).to_have_count(0)
    expect(admin_page.get_by_text("hat der Server nicht bestätigt")).to_be_visible()
    expect(admin_page.get_by_role("heading", level=1, name="Seitenraum neu")).to_be_visible()


def test_saving_the_old_value_again_after_an_unclear_outcome_is_sent(admin_page: Page) -> None:
    _create_with_unreadable_answer(admin_page, "Ruecknahme")
    writes: list[str] = []
    down = {"on": False}

    def answer(route: Route) -> None:
        if route.request.method != "GET":
            writes.append(route.request.method)
            if len(writes) > 1:
                route.continue_()
                return
            down["on"] = True
            _unreadable(route)
        elif down["on"] and route.request.url.endswith("/ui-api/rooms"):
            route.fulfill(status=500, body="x")
        else:
            route.continue_()

    admin_page.get_by_role("button", name="Raum Ruecknahme bearbeiten").click()
    dialog = admin_page.get_by_role("dialog")
    dialog.get_by_label("Anzeigename").fill("Ruecknahme neu")
    admin_page.route("**/ui-api/**", answer)
    dialog.get_by_role("button", name="Speichern").click()
    expect(dialog.get_by_role("alert")).to_contain_text("unklar")
    down["on"] = False
    dialog.get_by_label("Anzeigename").fill("Ruecknahme")
    dialog.get_by_role("button", name="Speichern").click()
    expect(admin_page.get_by_role("dialog")).to_have_count(0)
    assert len(writes) == 2


def test_late_unclear_answer_does_not_land_in_the_next_dialog(admin_page: Page) -> None:
    held: list[Route] = []

    def answer(route: Route) -> None:
        if route.request.method == "GET":
            route.continue_()
        else:
            held.append(route)

    admin_page.route("**/ui-api/**", answer)
    _create_with_unreadable_answer(admin_page, "Spaetraum", via_button=True)
    dialog = admin_page.get_by_role("dialog")
    dialog.get_by_role("button", name="Abbrechen").click()
    expect(dialog).to_have_count(0)
    admin_page.get_by_test_id("room-create").click()
    dialog.get_by_label("Anzeigename").fill("Zweiter")
    _unreadable(held[0])
    # Der Hinweis zum ersten Raum erscheint auf der Seite, der zweite Dialog bleibt unberührt.
    expect(admin_page.get_by_text("ob „Spaetraum“ angelegt wurde")).to_be_attached()
    expect(dialog.get_by_label("Anzeigename")).to_have_value("Zweiter")
    expect(dialog.get_by_role("alert")).to_have_count(0)


def test_reread_notice_waits_for_the_newest_list_and_reads_once(admin_page: Page) -> None:
    held: list[Route] = []
    reads: list[str] = []
    sent = {"on": False}

    def answer(route: Route) -> None:
        if route.request.method != "GET":
            sent["on"] = True
            _unreadable(route)
        elif sent["on"] and route.request.url.endswith("/ui-api/rooms"):
            held.append(route)
        else:
            route.continue_()

    admin_page.route("**/ui-api/**", answer)
    _create_with_unreadable_answer(admin_page, "Warteraum", via_button=True)
    dialog = admin_page.get_by_role("dialog")
    # Erst abbrechen, wenn die Antwort angekommen ist: Wer schneller klickt, löst nur eine
    # Lesung aus statt zwei (Antwort und Schließen).
    expect(dialog.get_by_role("alert")).to_contain_text("unklar")
    dialog.get_by_role("button", name="Abbrechen").click()
    expect(dialog).to_have_count(0)
    deadline = time.monotonic() + 5
    while len(held) < 2 and time.monotonic() < deadline:
        admin_page.wait_for_timeout(50)
    assert len(held) == 2
    held[0].continue_()
    admin_page.wait_for_timeout(500)
    expect(admin_page.get_by_text("Die Raumliste ist neu geladen")).to_have_count(0)
    held[1].continue_()
    expect(admin_page.get_by_text("Die Raumliste ist neu geladen")).to_be_visible()
    expect(admin_page.get_by_role("main").get_by_text("Warteraum", exact=True)).to_be_visible()

    admin_page.unroute("**/ui-api/**")
    admin_page.route("**/ui-api/**", _unreadable)

    def count(request: Request) -> None:
        if request.method == "GET" and request.url.endswith("/ui-api/rooms"):
            reads.append(request.url)

    admin_page.on("request", count)
    _create_with_unreadable_answer_here(admin_page, "Einmalraum")
    expect(admin_page.get_by_role("dialog")).to_have_count(0)
    admin_page.wait_for_timeout(500)
    assert len(reads) == 1


def test_unreadable_answer_keeps_the_input_while_the_list_cannot_be_read(
    admin_page: Page,
) -> None:
    down = {"on": False}

    def answer(route: Route) -> None:
        if route.request.method != "GET":
            down["on"] = True
            _unreadable(route)
        elif down["on"] and route.request.url.endswith("/ui-api/rooms"):
            route.fulfill(status=500, body="x")
        else:
            route.continue_()

    admin_page.route("**/ui-api/**", answer)
    _create_with_unreadable_answer(admin_page, "Stauraum", via_button=True)
    dialog = admin_page.get_by_role("dialog")
    notice = dialog.get_by_role("alert")
    expect(notice).to_contain_text("nicht lesbar")
    expect(notice).to_contain_text("unklar")
    expect(notice).not_to_contain_text("noch einmal")
    expect(dialog.get_by_label("Anzeigename")).to_have_value("Stauraum")
    down["on"] = False
    dialog.get_by_role("button", name="Abbrechen").click()
    expect(admin_page.get_by_role("main").get_by_text("Stauraum", exact=True)).to_be_visible()
