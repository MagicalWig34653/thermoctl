"""Gerätekarte am Handy (Karte 361BEAD1): Anschlusspunkte und Werkzeugleiste.

Anschlüsse haben mindestens 24 px Trefferfläche. In der Übersicht liegen die Zeilen enger
als 24 px; ein Antippen vergrößert deshalb erst, verbunden wird im vergrößerten Zustand.
Die selten gebrauchten Werkzeuge stehen am Handy hinter „Mehr“.
"""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from playwright.sync_api import Browser, Page, expect

from browser_tests.live_server import LiveServer, _live_server
from tools.screenshot_seed import seed_demo

pytestmark = pytest.mark.browser

SIZES = """() => [...document.querySelectorAll('.dm-port')].map((e) => {
  const r = e.getBoundingClientRect(); return Math.min(r.width, r.height); })"""


@pytest.fixture(scope="module")
def demo_server() -> Iterator[LiveServer]:
    for server in _live_server(""):
        with server.session() as session:
            seed_demo(session, server.admin_password)
        yield server


def _open(
    browser: Browser, server: LiveServer, width: int, theme: str, height: int = 844
) -> Page:
    context = browser.new_context(
        base_url=server.base_url,
        viewport={"width": width, "height": height if width < 600 else 900},
        color_scheme=theme,  # type: ignore[arg-type]
        has_touch=width < 600,
        is_mobile=width < 600,
        locale="de-DE",
        reduced_motion="reduce",
    )
    page = context.new_page()
    page.goto("/app/login")
    page.get_by_label("Benutzername").fill(server.admin_username)
    page.get_by_label("Passwort", exact=True).fill(server.admin_password)
    page.get_by_role("button", name="Anmelden", exact=True).click()
    page.wait_for_url(lambda url: not url.endswith("/login"))
    page.goto("/app/geraete/karte")
    expect(page.get_by_test_id("map-world")).to_have_attribute("data-ready", "true")
    expect(page.get_by_test_id("port").first).to_be_visible()
    return page


@pytest.mark.parametrize("theme", ["light", "dark"])
@pytest.mark.parametrize("width", [390])
def test_ports_are_at_least_24px(
    browser: Browser, demo_server: LiveServer, width: int, theme: str
) -> None:
    page = _open(browser, demo_server, width, theme)
    sizes = page.evaluate(SIZES)
    assert sizes and min(sizes) >= 23.9, f"kleinster Anschluss: {min(sizes):.1f}px"
    page.context.close()


def test_tap_in_overview_zooms_first_then_picks(browser: Browser, demo_server: LiveServer) -> None:
    page = _open(browser, demo_server, 390, "light")
    zoom = page.get_by_test_id("zoom-label")
    expect(zoom).to_have_text("45 %")
    port = page.locator('.dm-port[data-dir="out"]:not([disabled])').first
    port.tap()
    expect(zoom).to_have_text("75 %")
    expect(page.locator('.dm-port[data-state="active"]')).to_have_count(0)
    expect(port).to_be_in_viewport()
    # Nur ein Blick: Die Vergrößerung wird nicht als Anordnung gespeichert (die gilt auch am PC).
    page.wait_for_timeout(1500)
    expect(page.get_by_test_id("layout-status")).to_have_attribute("data-state", "idle")
    port.tap()
    expect(page.locator('.dm-port[data-state="active"]')).to_have_count(1)
    page.context.close()


def test_rare_tools_are_folded_on_the_phone(browser: Browser, demo_server: LiveServer) -> None:
    page = _open(browser, demo_server, 390, "light")
    rare = [page.get_by_test_id(t) for t in ("fold-collapse", "fold-expand", "layout-reset")]
    for control in rare:
        expect(control).to_be_hidden()
    expect(page.get_by_role("button", name="Karte vergrößern")).to_be_visible()
    search = page.get_by_label("Gerätekarte durchsuchen")
    legend = page.get_by_label("Legende")
    rare += [search, legend]
    expect(search).to_be_hidden()
    expect(legend).to_be_hidden()
    more = page.get_by_test_id("map-more")
    expect(more).to_have_attribute("aria-expanded", "false")
    more.click()
    expect(more).to_have_attribute("aria-expanded", "true")
    for control in rare:
        expect(control).to_be_visible()
    page.context.close()


def test_all_tools_visible_on_desktop(browser: Browser, demo_server: LiveServer) -> None:
    page = _open(browser, demo_server, 1280, "light")
    expect(page.get_by_test_id("map-more")).to_be_hidden()
    expect(page.get_by_test_id("fold-collapse")).to_be_visible()
    expect(page.get_by_test_id("layout-reset")).to_be_visible()
    page.context.close()


def test_mouse_hit_areas_never_overlap(browser: Browser, demo_server: LiveServer) -> None:
    """Mit der Maus verbindet ein Klick sofort: Flächen benachbarter Anschlüsse dürfen sich
    auch verkleinert nicht überdecken, sonst trifft man die Nachbarzeile."""
    page = _open(browser, demo_server, 1280, "light")
    for _ in range(2):
        page.get_by_role("button", name="Karte verkleinern").click()
    overlaps = page.evaluate("""() => {
      const r = [...document.querySelectorAll('.dm-port')].map((e) => e.getBoundingClientRect());
      return r.filter((a, i) => r.slice(i + 1).some((b) => a.left < b.right - 0.5
        && b.left < a.right - 0.5 && a.top < b.bottom - 0.5 && b.top < a.bottom - 0.5)).length;
    }""")
    assert overlaps == 0, f"{overlaps} Anschlüsse überdecken einen Nachbarn"
    page.context.close()


SURFACE = """() => { const r = document.querySelector('[data-testid=map-surface]')
  .getBoundingClientRect(); return [r.top, r.bottom, r.height, innerHeight]; }"""


@pytest.mark.parametrize("theme", ["light", "dark"])
@pytest.mark.parametrize("width,height", [(390, 844), (375, 667)])
def test_map_fits_the_first_screen(
    browser: Browser, demo_server: LiveServer, width: int, height: int, theme: str
) -> None:
    page = _open(browser, demo_server, width, theme, height)
    page.wait_for_timeout(300)
    top, bottom, size, screen = page.evaluate(SURFACE)
    assert bottom <= screen, f"Karte abgeschnitten: {top:.0f}..{bottom:.0f} bei {screen}px"
    assert size >= 300 and screen - bottom <= 72, f"Karte füllt den Rest nicht: {size:.0f}px"
    expect(page.get_by_role("button", name="Liste", exact=True)).to_be_in_viewport()
    page.context.close()


# Gemessen wird, was auf dem Bildschirm liegt: Kästen von „Einklappen“ und Griff, Breite der Linien.
CHROME = """() => {
  const box = (e) => { const r = e.getBoundingClientRect(); return Math.min(r.width, r.height); };
  const min = (q) => Math.min(...[...document.querySelectorAll(q)].map(box));
  const wire = document.querySelector('.dm-wire-hit');
  return { collapse: min('.dm-collapse'), grip: min('.dm-grip'), port: min('.dm-port'),
    wire: parseFloat(getComputedStyle(wire).strokeWidth) * wire.getScreenCTM().a };
}"""


def _zoom_out(page: Page, how: str) -> None:
    if how == "fit":
        page.get_by_role("button", name="Einpassen").tap()
    elif how == "smaller":
        page.get_by_role("button", name="Karte verkleinern").tap()
    page.wait_for_timeout(200)


@pytest.mark.parametrize("how", ["start", "smaller", "fit"])
@pytest.mark.parametrize("width,height", [(390, 844), (375, 667)])
def test_map_chrome_is_at_least_24px_at_every_zoom(
    browser: Browser, demo_server: LiveServer, width: int, height: int, how: str
) -> None:
    """„Einklappen“, Griff und Linien immer; Anschlüsse in der Startansicht. Verkleinert dürfen
    Anschlüsse darunter liegen, weil ein Tipp dort erst vergrößert (Entscheidung 13.12.2026)."""
    page = _open(browser, demo_server, width, "light", height)
    _zoom_out(page, how)
    sizes = page.evaluate(CHROME)
    print(width, height, how, page.get_by_test_id("zoom-label").inner_text(), sizes)
    for name in ("collapse", "grip", "wire"):
        assert sizes[name] >= 23.9, f"{how}: {name} nur {sizes[name]:.1f}px"
    if how == "start":
        assert sizes["port"] >= 23.9, f"Anschluss nur {sizes['port']:.1f}px"
    page.context.close()


@pytest.mark.parametrize("how", ["smaller", "fit"])
@pytest.mark.parametrize("width,height", [(390, 844), (375, 667)])
def test_tap_on_a_small_port_zooms_first(
    browser: Browser, demo_server: LiveServer, width: int, height: int, how: str
) -> None:
    page = _open(browser, demo_server, width, "light", height)
    _zoom_out(page, how)
    port = page.locator('.dm-port[data-dir="out"]:not([disabled])').first
    port.tap()
    expect(page.get_by_test_id("zoom-label")).to_have_text("75 %")
    expect(page.locator('.dm-port[data-state="active"]')).to_have_count(0)
    page.context.close()


def test_the_hint_covers_no_part_of_the_map(browser: Browser, demo_server: LiveServer) -> None:
    for height in (844, 667):
        page = _open(browser, demo_server, 390, "light", height)
        surface = page.get_by_test_id("map-surface").bounding_box()
        hint = page.get_by_test_id("map-status").bounding_box()
        assert surface and hint
        assert hint["y"] >= surface["y"] + surface["height"], "Hinweis liegt über der Karte"
        assert hint["y"] + hint["height"] <= height, "Hinweis unter dem ersten Bildschirm"
        page.context.close()


ON_WIRE = """() => { for (const e of document.querySelectorAll('.dm-wire-hit')) {
  for (let f = 0.3; f < 0.8; f += 0.05) {
    const p = e.getPointAtLength(e.getTotalLength() * f).matrixTransform(e.getScreenCTM());
    if (p.y < innerHeight - 90 && document.elementFromPoint(p.x, p.y) === e) return [p.x, p.y];
  } } return null; }"""


def test_line_tap_selects_and_swipe_on_a_line_pans(
    browser: Browser, demo_server: LiveServer
) -> None:
    page = _open(browser, demo_server, 390, "light")
    world = page.get_by_test_id("map-world")
    x, y = page.evaluate(ON_WIRE)
    before = world.get_attribute("style")
    cdp = page.context.new_cdp_session(page)

    def touch(kind: str, points: list[dict[str, float]]) -> None:
        cdp.send("Input.dispatchTouchEvent", {"type": kind, "touchPoints": points})

    touch("touchStart", [{"x": x, "y": y}])
    for step in range(1, 6):
        touch("touchMove", [{"x": x - 12 * step, "y": y}])
    touch("touchEnd", [])
    expect(world).not_to_have_attribute("style", before or "")
    expect(page.get_by_test_id("line-panel")).to_have_count(0)
    x, y = page.evaluate(ON_WIRE)
    page.touchscreen.tap(x, y)
    expect(page.get_by_test_id("line-panel")).to_be_in_viewport()
    # Der Fokus vom Antippen zieht keinen Rahmen um die Linie (die Auswahl zeigt die dicke Linie).
    ring = page.evaluate("() => getComputedStyle(document.activeElement).outlineStyle")
    assert ring == "none", f"Rahmen um die angetippte Linie: {ring}"
    page.context.close()
