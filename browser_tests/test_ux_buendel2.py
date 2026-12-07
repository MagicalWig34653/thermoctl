"""UX-Bündel U19, U21, U23, U15, U17 im echten Browser (Prüfung 2026-12-05).

Mit `THERMOCTL_SHOTS_DIR` entstehen Bilder je Breite (390/1280) und Thema (hell/dunkel).
"""

# ruff: noqa: E501  (Bildunterschriften und Signaturen bewusst in einer Zeile)

from __future__ import annotations

import json
import os

import pytest
from playwright.sync_api import Browser, Page, expect

from browser_tests.live_server import LiveServer
from browser_tests.seed import create_notbetrieb_zone, create_schedule_zone, create_stage_zone

pytestmark = pytest.mark.browser

SIZES = [(1280, 900), (390, 844)]
THEMES = ["light", "dark"]


def _login(browser: Browser, live: LiveServer, width: int, height: int, theme: str) -> Page:
    ctx = browser.new_context(
        base_url=live.base_url,
        viewport={"width": width, "height": height},
        color_scheme=theme,  # type: ignore[arg-type]
        has_touch=width < 600,
        is_mobile=width < 600,
    )
    page = ctx.new_page()
    page.add_init_script(f"try{{localStorage.setItem('thermoctl-theme','{theme}')}}catch(e){{}}")
    page.goto("/login")
    page.get_by_label("Benutzername").fill(live.admin_username)
    page.get_by_label("Passwort").fill(live.admin_password)
    page.get_by_role("button", name="Anmelden", exact=True).click()
    page.wait_for_url(lambda url: "/login" not in url)
    return page


def _shot(page: Page, name: str, width: int, theme: str, caption: str, full: bool = True) -> None:
    shots = os.environ.get("THERMOCTL_SHOTS_DIR")
    if not shots:
        return
    phase = os.environ.get("THERMOCTL_SHOTS_PHASE", "nachher")
    caption = f"{phase.capitalize()} · {caption}"
    name = f"{name}-{phase}"
    os.makedirs(shots, exist_ok=True)
    page.evaluate(
        """(t) => { const d = document.createElement('div'); d.textContent = t;
        d.style.cssText = 'position:sticky;top:0;z-index:99999;background:#fff3b0;color:#000;'
          + 'padding:6px 10px;font:600 13px system-ui;border-bottom:2px solid #c9a400';
        document.body.prepend(d); }""",
        caption,
    )
    page.wait_for_timeout(500)  # Dialog-Animation abwarten
    page.screenshot(path=f"{shots}/{name}-{width}-{theme}.png", full_page=full)


@pytest.fixture(scope="module")
def notbetrieb_room(live_server: LiveServer) -> int:
    with live_server.session() as session:
        zone = create_notbetrieb_zone(session, "Notbetrieb-Bad")
        session.commit()
        return int(zone.id)


@pytest.mark.parametrize("theme", THEMES)
@pytest.mark.parametrize("width,height", SIZES)
def test_u19_sensor_and_decision_do_not_contradict_notbetrieb(
    browser: Browser,
    live_server: LiveServer,
    notbetrieb_room: int,
    width: int,
    height: int,
    theme: str,
) -> None:
    page = _login(browser, live_server, width, height, theme)
    try:
        page.goto(f"/app/raeume/{notbetrieb_room}")
        page.locator("#rt-title").wait_for(state="attached")
        if width < 600:
            page.get_by_role("tab", name="Technik").click()
        expect(page.get_by_text("Regelentscheidung").first).to_be_visible()
        _shot(
            page,
            "u19",
            width,
            theme,
            "Hier prüfen: Sensor, Regelentscheidung und Notbetrieb sagen dasselbe (Raumseite, Technik).",
        )
        sensor = (
            page.locator("details")
            .filter(has=page.locator("summary", has_text="Sensor"))
            .locator("dl")
            .first
        )
        expect(sensor).to_contain_text("Meldet keinen Wert (Notbetrieb)")
        expect(sensor).not_to_contain_text("In Ordnung")
        expect(sensor).not_to_contain_text("Messwert hängt")
        decision = (
            page.locator("details")
            .filter(has=page.locator("summary", has_text="Regelentscheidung"))
            .locator("dl")
            .first
        )
        expect(decision).not_to_contain_text("Sollwert erreicht")
        expect(decision).not_to_contain_text("Keine Heizanforderung")
        expect(decision).to_contain_text("Notbetrieb")
    finally:
        page.context.close()


@pytest.mark.parametrize("theme", THEMES)
@pytest.mark.parametrize("width,height", SIZES)
def test_u21_start_and_rooms_use_one_word(
    browser: Browser, live_server: LiveServer, width: int, height: int, theme: str
) -> None:
    page = _login(browser, live_server, width, height, theme)

    def empty_rooms(route):  # type: ignore[no-untyped-def]
        response = route.fetch()
        body = response.json()
        body["rooms"] = []
        route.fulfill(response=response, body=json.dumps(body))

    try:
        page.route("**/ui-api/rooms", empty_rooms)
        page.goto("/app/")
        box = page.get_by_test_id("empty-zones")
        expect(box).to_be_visible()
        _shot(
            page,
            "u21",
            width,
            theme,
            "Hier prüfen: Startseite und Knopf sagen „Raum“, wie die Seite dahinter.",
        )
        expect(box).not_to_contain_text("Zone")
        expect(box.get_by_role("link", name="Ersten Raum anlegen")).to_be_visible()
    finally:
        page.context.close()


@pytest.mark.parametrize("theme", THEMES)
@pytest.mark.parametrize("width,height", SIZES)
def test_u23_display_name_comes_first_and_technical_name_has_example(
    browser: Browser, live_server: LiveServer, width: int, height: int, theme: str
) -> None:
    with live_server.session() as session:
        create_schedule_zone(session, f"Vorhanden-{width}-{theme}")
        session.commit()
    page = _login(browser, live_server, width, height, theme)
    try:
        page.goto("/app/uebersicht/raeume")
        page.get_by_test_id("room-create").click()
        dialog = page.get_by_role("dialog")
        expect(dialog).to_be_visible()
        _shot(
            page,
            "u23",
            width,
            theme,
            "Hier prüfen: Anzeigename zuerst, technischer Name mit Beispiel und Format.",
            full=False,
        )
        expect(
            dialog.get_by_label("Technischer Name")
        ).to_be_visible()  # Felder erst nach dem Aufbau lesen
        labels = dialog.locator("label").all_inner_texts()
        assert labels.index("Anzeigename") < labels.index("Technischer Name"), labels
        technical = dialog.get_by_label("Technischer Name")
        # Das Beispiel steht im Hinweis, nicht als Platzhalter (sähe wie ein Wert aus).
        expect(technical).not_to_have_attribute("placeholder", "wohnzimmer")
        expect(dialog).to_contain_text("zum Beispiel „wohnzimmer“")
        expect(dialog).to_contain_text("höchstens 64 Zeichen")
    finally:
        page.context.close()


@pytest.mark.parametrize("theme", THEMES)
@pytest.mark.parametrize("width,height", SIZES)
def test_u15_appearance_dialog_is_german_and_accents_are_distinct(
    browser: Browser, live_server: LiveServer, width: int, height: int, theme: str
) -> None:
    page = _login(browser, live_server, width, height, theme)
    try:
        page.goto("/app/")
        page.get_by_label("Darstellung ändern").click()
        dialog = page.get_by_role("dialog")
        expect(dialog).to_be_visible()
        _shot(
            page,
            "u15",
            width,
            theme,
            "Hier prüfen: „Leuchten“ statt „Glow“; die Akzentfarben unterscheiden sich sichtbar.",
            full=False,
        )
        expect(dialog.get_by_text("Leuchten", exact=True)).to_be_visible()
        expect(dialog).not_to_contain_text("Glow")
        # B2: der Haken auf Himmelblau ist dunkel (nicht fest weiß) und hebt sich ab.
        dialog.get_by_label("Himmelblau", exact=True).click()
        check = dialog.get_by_label("Himmelblau", exact=True).locator("svg")
        expect(check).to_be_visible()
        assert check.get_attribute("stroke") == "#000000"
    finally:
        page.context.close()


_TO_RGB = """e => { const c = document.createElement('canvas').getContext('2d');
  c.fillStyle = '#000'; c.fillStyle = getComputedStyle(e).backgroundColor; c.fillRect(0, 0, 1, 1);
  return Array.from(c.getImageData(0, 0, 1, 1).data).slice(0, 3); }"""


def _luminance(rgb: list[int]) -> float:
    lin = [(v / 255 / 12.92) if v / 255 <= 0.04045 else ((v / 255 + 0.055) / 1.055) ** 2.4 for v in rgb]
    return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]


# Abnahme f-f42c7263 Runde 2: gerenderte Farbe des Farbfelds gegen den Dialoggrund (B1 Rest) und
# Hellmodus-Kontrast der Akzentfläche (B7); Soll: Dunkel mindestens 3 : 1, Hell nicht schlechter als vor U15.
@pytest.mark.parametrize("theme", THEMES)
@pytest.mark.parametrize("width,height", SIZES)
def test_b1_b7_swatch_and_fill_contrast(
    browser: Browser, live_server: LiveServer, width: int, height: int, theme: str
) -> None:
    page = _login(browser, live_server, width, height, theme)
    try:
        page.goto("/app/")
        page.get_by_label("Darstellung ändern").click()
        dialog = page.get_by_role("dialog")
        expect(dialog).to_be_visible()
        ground = _luminance(dialog.evaluate(_TO_RGB))
        floors = {"Purpur": 3.96, "Himmelblau": 2.77, "Koralle": 2.80} if theme == "light" else {}
        for label in ["Indigo", "Braun", "Schiefer", *floors]:
            swatch = dialog.get_by_label(label, exact=True)
            lum = _luminance(swatch.evaluate(_TO_RGB))
            if theme == "dark":
                ratio = (max(lum, ground) + 0.05) / (min(lum, ground) + 0.05)
                assert ratio >= 3, f"{label} dunkel {ratio:.2f}"
            elif label in floors:
                ratio = 1.05 / (lum + 0.05)
                assert ratio >= floors[label] - 0.005, f"{label} hell {ratio:.2f}"
    finally:
        page.context.close()


@pytest.mark.parametrize("theme", THEMES)
@pytest.mark.parametrize("width,height", SIZES)
def test_u17_label_and_value_share_a_line(
    browser: Browser,
    live_server: LiveServer,
    notbetrieb_room: int,
    width: int,
    height: int,
    theme: str,
) -> None:
    page = _login(browser, live_server, width, height, theme)
    try:
        page.goto(f"/app/raeume/{notbetrieb_room}")
        page.locator("#rt-title").wait_for(state="attached")
        if width < 600:
            page.get_by_role("tab", name="Technik").click()
        expect(page.get_by_text("Regelentscheidung").first).to_be_visible()
        _shot(
            page,
            "u17",
            width,
            theme,
            "Hier prüfen: „Ergebnis“ und sein Wert stehen auf einer Linie.",
        )
        grid = (
            page.locator("details")
            .filter(has=page.locator("summary", has_text="Regelentscheidung"))
            .locator("dl")
            .first
        )
        expect(grid).to_be_visible()
        # Oberkante der Schrift (Textbox, nicht der Zelle) von Bezeichnung und Wert je Zeile.
        tops = grid.evaluate(
            """(dl) => {
              const top = (el) => { const r = document.createRange(); r.selectNodeContents(el);
                const b = r.getClientRects()[0]; return b.top + b.height; };
              const out = [];
              const cells = [...dl.children];
              for (let i = 0; i < cells.length; i += 2) {
                const label = cells[i].firstChild;
                out.push([top(label), top(cells[i + 1])]);
              }
              return out;
            }"""
        )
        for label_bottom, value_bottom in tops:
            assert abs(label_bottom - value_bottom) <= 2, tops
    finally:
        page.context.close()


@pytest.mark.parametrize("theme", THEMES)
@pytest.mark.parametrize("width,height", SIZES)
def test_b1_notbetrieb_shows_no_actual_value_on_the_room_page(
    browser: Browser,
    live_server: LiveServer,
    notbetrieb_room: int,
    width: int,
    height: int,
    theme: str,
) -> None:
    page = _login(browser, live_server, width, height, theme)
    try:
        page.goto(f"/app/raeume/{notbetrieb_room}")
        page.locator("#rt-title").wait_for(state="attached")
        ist = page.get_by_test_id("ist")
        expect(ist).to_be_visible()
        _shot(
            page,
            "u19-ist",
            width,
            theme,
            "Hier prüfen: Im Notbetrieb steht bei „Ist“ kein Wert, nur „Kein aktueller Wert (Notbetrieb)“; zum Fühler gibt es eine Aussage.",
            full=False,
        )
        expect(ist).to_have_text("—")
        expect(ist).not_to_contain_text("21,5")
        expect(page.get_by_test_id("measurement-line")).to_have_text(
            "Kein aktueller Wert (Notbetrieb)"
        )
    finally:
        page.context.close()


STAGES = [
    ("ersatzquelle", "Meldet keinen Wert, Ersatz misst", "Ersatz misst"),
    ("rueckkehrpruefung", "Meldet wieder, wird geprüft", "Fühler wieder da, wird geprüft"),
]


@pytest.mark.parametrize("theme", THEMES)
@pytest.mark.parametrize("width,height", SIZES)
@pytest.mark.parametrize("stage,sensor_text,line_text", STAGES)
def test_b2_precursor_stages_say_one_thing_about_the_sensor(
    browser: Browser,
    live_server: LiveServer,
    stage: str,
    sensor_text: str,
    line_text: str,
    width: int,
    height: int,
    theme: str,
) -> None:
    with live_server.session() as session:
        zone = create_stage_zone(
            session, f"Stufe-{stage}-{width}-{theme}", stage, "Wandregler Flur"
        )
        session.commit()
        room = int(zone.id)
    page = _login(browser, live_server, width, height, theme)
    try:
        page.goto(f"/app/raeume/{room}")
        page.locator("#rt-title").wait_for(state="attached")
        if width < 600:
            page.get_by_role("tab", name="Technik").click()
        expect(page.get_by_text("Regelentscheidung").first).to_be_visible()
        _shot(
            page,
            f"u19-{stage}",
            width,
            theme,
            f"Hier prüfen ({stage}): Sensor-Karte, Hinweis und Zeile „Ist“ sagen dasselbe; die Zeile „Messwert hängt“ entfällt.",
        )
        sensor = (
            page.locator("details")
            .filter(has=page.locator("summary", has_text="Sensor"))
            .locator("dl")
            .first
        )
        expect(sensor).to_contain_text(sensor_text)
        expect(sensor).not_to_contain_text("In Ordnung")
        expect(sensor).not_to_contain_text("Messwert hängt")
        if width < 600:
            page.get_by_role("tab", name="Bedienung").click()
        expect(page.get_by_test_id("measurement-line")).to_contain_text(line_text)
        expect(page.get_by_test_id("ist")).to_contain_text("21,5")
    finally:
        page.context.close()


@pytest.mark.parametrize("theme", THEMES)
@pytest.mark.parametrize("width,height", SIZES)
def test_b4_empty_submit_reports_the_first_field_first(
    browser: Browser, live_server: LiveServer, width: int, height: int, theme: str
) -> None:
    page = _login(browser, live_server, width, height, theme)
    try:
        page.goto("/app/uebersicht/raeume")
        page.get_by_test_id("room-create").click()
        dialog = page.get_by_role("dialog")
        dialog.get_by_role("button", name="Raum anlegen").click()
        expect(dialog.get_by_text("Bitte einen Anzeigenamen eingeben.")).to_be_visible()
        expect(dialog.get_by_text("Bitte einen technischen Namen eingeben.")).to_have_count(0)
        _shot(
            page,
            "u23-leer",
            width,
            theme,
            "Hier prüfen: Beide Felder leer abgeschickt, die Meldung steht am ersten Feld (Anzeigename).",
            full=False,
        )
    finally:
        page.context.close()


@pytest.mark.parametrize("theme", THEMES)
@pytest.mark.parametrize("width,height", SIZES)
def test_b8_dashboard_tile_shows_no_actual_value_in_notbetrieb(
    browser: Browser,
    live_server: LiveServer,
    notbetrieb_room: int,
    width: int,
    height: int,
    theme: str,
) -> None:
    page = _login(browser, live_server, width, height, theme)
    try:
        page.goto("/app/")
        page.get_by_test_id("edit-layout").click()
        page.get_by_test_id("open-gallery").click()
        page.get_by_role("button", name="Raum bedienen hinzufügen").dispatch_event("click")
        page.get_by_role("button", name="Fertig").dispatch_event("click")
        # Die neue Kachel zeigt zuerst einen anderen Raum: den Notbetriebs-Raum einstellen.
        picker = (
            page.locator("select")
            .filter(has=page.locator("option", has_text="Notbetrieb-bad"))
            .first
        )
        picker.select_option(label="Notbetrieb-bad")
        page.get_by_test_id("save").dispatch_event("click")
        tile = page.get_by_test_id("tile-control").filter(has_text="Notbetrieb-bad").first
        expect(tile).to_be_visible()
        _shot(
            page,
            "u19-kachel",
            width,
            theme,
            "Hier prüfen: Die Raumkachel der Übersicht zeigt im Notbetrieb bei „Ist“ keinen Wert („—“).",
        )
        expect(tile.get_by_label("Ist —")).to_be_visible()
        expect(tile).not_to_contain_text("21,5")
        # Auch die Raumkarte darunter („Deine Räume“) und die Raumliste zeigen keinen alten Wert.
        card = page.get_by_test_id("room-card").filter(has_text="Notbetrieb-bad").first
        expect(card).to_be_visible()
        expect(card).not_to_contain_text("21,5")
        page.goto("/app/uebersicht/raeume")
        row = page.get_by_test_id("room-row").filter(has_text="Notbetrieb-bad").first
        expect(row).to_be_visible()
        expect(row).not_to_contain_text("21,5")
    finally:
        page.context.close()
