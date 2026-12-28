"""HIG audit, high findings (card 404D31D2): measured in a real browser.

B1: at 200 % root font size nothing is cut off, overlapping or truncated.
B3: leaving a page with unsaved input asks first.
B19: dialogs are opaque, so their muted text keeps its contrast.
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from pathlib import Path

import pytest
from playwright.sync_api import Browser, Page, expect
from sqlalchemy import delete, select

from browser_tests.live_server import LiveServer
from thermoctl.db.models.absence import Absence
from thermoctl.db.models.vacation import Vacation
from thermoctl.domain.absence import end_absence
from tools.screenshot_seed import seed_demo
from tools.screenshots import _login

pytestmark = pytest.mark.browser

SIZES = {"phone": (390, 844), "desk": (1280, 900)}
EVIDENCE_SIZES = {**SIZES, "tablet": (820, 1180)}
PAGES = [
    "/app/",
    "/app/raeume/{zone_bad}",
    "/app/konto",
    "/app/personen/rechte",
    "/app/auswertung/verlauf",
    "/app/zeit/wochenplaene?zone={zone_bad}",
    "/app/system/betrieb",
]

# Verdana is about as wide as the Linux CI fallback (DejaVu Sans), so local runs see its wrapping.
_LARGE_TEXT = (
    "html { font-size: 200% !important }"
    " body, body * { font-family: Verdana, 'DejaVu Sans', sans-serif !important }"
)

# Anything sticking out of the viewport or its own card, truncated text, or overlapping blocks.
_PROBLEMS = """() => {
  const found = [];
  const root = document.documentElement;
  const box = (e) => e.getBoundingClientRect();
  if (root.scrollWidth > root.clientWidth) {
    // Name the innermost culprits: CI fonts are wider than local ones.
    const out = [...document.querySelectorAll('body *')]
      .filter((e) => box(e).right > root.clientWidth + 1)
      .slice(-4)
      .map((e) => [e.tagName, String(e.className).slice(0, 60),
        e.textContent.trim().slice(0, 30)].join(' '));
    found.push('page scrolls sideways ' + root.scrollWidth + ' ' + out.join(' | '));
  }
  const overlap = (a, b) => a && b
    && box(a).right > box(b).left + 1 && box(b).right > box(a).left + 1
    && box(a).bottom > box(b).top + 1 && box(b).bottom > box(a).top + 1;
  const q = (s) => document.querySelector(s);
  if (overlap(q('[data-testid=ist]'), q('[data-testid=soll]')))
    found.push('actual/target overlap');
  if (overlap(q('[data-testid=plan-card]'), q('[data-testid=plan-card] ~ *')))
    found.push('week plan cards overlap');
  if (overlap(q('header nav'), q('header [aria-label="Darstellung ändern"]')))
    found.push('top bar title under the button');
  const title = q('header nav span[aria-hidden], header nav span.shrink-0');
  const button = q('header [aria-label="Darstellung ändern"]');
  if (title && button && box(title).right > box(button).left) found.push('title runs into button');
  for (const card of document.querySelectorAll('[data-testid=state-cards] > li'))
    if (card.scrollWidth > card.clientWidth) found.push('state card spills');
  for (const e of document.querySelectorAll('[aria-label="Raum wählen"] span'))
    if (e.scrollWidth > e.clientWidth) found.push('room name truncated ' + e.textContent);
  // Squeezed to one letter per line.
  for (const e of document.querySelectorAll('main dd, main dt')) {
    const size = parseFloat(getComputedStyle(e).fontSize);
    if (e.textContent.trim().length > 3 && box(e).width > 0 && box(e).width < 2.5 * size)
      found.push('squeezed ' + e.textContent.trim().slice(0, 20));
  }
  for (const table of document.querySelectorAll('[data-testid=heating-table]'))
    if (table.parentElement.scrollWidth > table.parentElement.clientWidth)
      found.push('heating time cut off');
  // A short room name must not be broken into pieces.
  for (const cell of document.querySelectorAll('[data-testid=heating-table] tbody th[scope=row]'))
    if (box(cell).width && box(cell).width < 2.5 * parseFloat(getComputedStyle(cell).fontSize))
      found.push('squeezed ' + cell.textContent.trim());
  // Sticking out of the content column without a scrollbar, or cut off with an ellipsis.
  const main = q('main');
  const edge = box(main).right - parseFloat(getComputedStyle(main).paddingRight);
  const clipped = (e) => {
    for (let p = e.parentElement; p && p !== main; p = p.parentElement)
      if (getComputedStyle(p).overflowX !== 'visible') return true;
    return false;
  };
  for (const e of main.querySelectorAll('*')) {
    const style = getComputedStyle(e);
    if (!box(e).width || style.position === 'absolute' || style.position === 'fixed') continue;
    const label = e.tagName + ' ' + e.textContent.trim().slice(0, 30);
    if (box(e).right > edge + 1 && !clipped(e)) found.push('sticks out of the column ' + label);
    if (style.textOverflow === 'ellipsis' && e.scrollWidth > e.clientWidth)
      found.push('truncated ' + label);
  }
  return found;
}"""


@pytest.fixture(scope="module")
def demo(live_server: LiveServer) -> dict:
    with live_server.session() as session:
        return seed_demo(session, live_server.admin_password)


@pytest.fixture
def signed_in(
    browser: Browser, live_server: LiveServer, demo: dict, request: pytest.FixtureRequest
) -> Iterator[Page]:
    width, height = SIZES[getattr(request, "param", "phone")]
    context = browser.new_context(
        base_url=live_server.base_url,
        viewport={"width": width, "height": height},
        locale="de-DE",
        color_scheme="light",
        reduced_motion="reduce",
    )
    page = context.new_page()
    _login(page, live_server.admin_username, live_server.admin_password)
    yield page
    context.close()


def _settle(page: Page) -> None:
    page.wait_for_load_state("networkidle")
    # The lazy history card below the fold stays "loading" until it is scrolled to.
    pending = page.locator("main [data-loading]:visible").filter(has_not_text="sobald die Karte")
    expect(pending).to_have_count(0)


@pytest.mark.parametrize("signed_in", ["phone", "desk"], indirect=True)
@pytest.mark.parametrize("path", PAGES)
def test_large_text_fits(signed_in: Page, demo: dict, path: str) -> None:
    signed_in.goto(path.format_map(demo))
    _settle(signed_in)
    signed_in.add_style_tag(content=_LARGE_TEXT)
    signed_in.wait_for_timeout(300)
    assert signed_in.evaluate(_PROBLEMS) == []


def test_leaving_with_unsaved_input_asks_first(signed_in: Page) -> None:
    signed_in.goto("/app/heizung/regelvorgaben")
    _settle(signed_in)
    field = signed_in.locator("#rv-default_hysteresis_k")
    field.fill("0,7")
    questions: list[str] = []

    def dismiss(dialog) -> None:
        questions.append(dialog.message)
        dialog.dismiss()

    signed_in.on("dialog", dismiss)
    signed_in.get_by_role("button", name="Navigation öffnen").click()
    signed_in.locator("#app-sidebar a[href$='/app/konto']").click()
    assert len(questions) == 1
    assert "nicht gespeichert" in questions[0]
    expect(signed_in).to_have_url("/app/heizung/regelvorgaben")
    expect(field).to_have_value("0,7")

    signed_in.evaluate("history.back()")
    signed_in.wait_for_timeout(500)
    assert len(questions) == 2
    expect(signed_in).to_have_url("/app/heizung/regelvorgaben")
    expect(field).to_have_value("0,7")

    signed_in.get_by_role("button", name="Navigation öffnen").click()
    signed_in.locator("#app-sidebar").get_by_role("button", name="Abmelden").click()
    assert len(questions) == 3
    expect(field).to_have_value("0,7")
    signed_in.keyboard.press("Escape")

    signed_in.remove_listener("dialog", dismiss)
    signed_in.once("dialog", lambda dialog: dialog.accept())
    signed_in.get_by_role("button", name="Navigation öffnen").click()
    signed_in.locator("#app-sidebar a[href$='/app/konto']").click()
    expect(signed_in).to_have_url("/app/konto")


def test_dialog_background_is_opaque(signed_in: Page) -> None:
    signed_in.goto("/app/uebersicht/raeume")
    _settle(signed_in)
    signed_in.get_by_role("button", name="Raum anlegen").first.click()
    dialog = signed_in.locator("[data-slot=dialog-content]")
    colour = dialog.evaluate("e => getComputedStyle(e).backgroundColor")
    assert "/" not in colour and not colour.startswith("rgba"), colour


# B3: forms without the shared save row. (page, field selector, value)
UNSAVED_FORMS = [
    ("/app/heizung/modi", "[data-testid=modes] form input[required]", "Lesen"),
    ("/app/konto", "input[autocomplete=current-password]", "not-saved"),
    ("/app/system/verbindungen", "#meross-email-input", "someone@example.org"),
    ("/app/system/meldungen", "#recipient-url", "https://example.org/hook"),
]


def _leaving_asks(page: Page) -> bool:
    """Click the help link in the sidebar and refuse; report whether the app asked."""
    questions: list[str] = []

    def dismiss(dialog) -> None:
        questions.append(dialog.message)
        dialog.dismiss()

    page.on("dialog", dismiss)
    page.get_by_role("button", name="Navigation öffnen").click()
    page.locator("#app-sidebar a[href$='/app/hilfe']").click()
    page.wait_for_timeout(300)
    page.remove_listener("dialog", dismiss)
    return len(questions) == 1


@pytest.mark.parametrize("path,selector,value", UNSAVED_FORMS)
def test_unsaved_form_asks_first(
    signed_in: Page, demo: dict, path: str, selector: str, value: str
) -> None:
    signed_in.goto(path.format_map(demo))
    _settle(signed_in)
    field = signed_in.locator(selector).first
    if not field.is_visible():  # the recipient form sits in a disclosure
        signed_in.locator("details", has=signed_in.locator(selector)).locator("summary").click()
    field.fill(value)
    assert _leaving_asks(signed_in)
    expect(field).to_have_value(value)


def test_closing_the_new_time_dialog_asks_first(signed_in: Page, demo: dict) -> None:
    signed_in.goto("/app/zeit/wochenplaene?zone={zone_bad}".format_map(demo))
    _settle(signed_in)
    signed_in.get_by_test_id("new-time-open").click()
    field = signed_in.locator("#newtime-point-time")
    field.fill("07:45")
    questions: list[str] = []

    def dismiss(dialog) -> None:
        questions.append(dialog.message)
        dialog.dismiss()

    signed_in.on("dialog", dismiss)
    signed_in.keyboard.press("Escape")
    signed_in.wait_for_timeout(300)
    assert len(questions) == 1
    expect(field).to_have_value("07:45")


def test_unsaved_vacation_asks_first(
    signed_in: Page, live_server: LiveServer, demo: dict
) -> None:
    # The demo data has a planned vacation, which hides the form.
    with live_server.session() as session:
        session.execute(delete(Vacation))
        session.commit()
    signed_in.goto("/app/zeit/anlagenurlaub")
    _settle(signed_in)
    field = signed_in.locator("[data-testid=vacation] input[type=date]").first
    field.fill("2030-01-10")
    assert _leaving_asks(signed_in)
    expect(field).to_have_value("2030-01-10")


def test_unsaved_absence_asks_first(
    browser: Browser, live_server: LiveServer, demo: dict
) -> None:
    # The form is in the tenant view only; the demo tenant already has an absence.
    with live_server.session() as session:
        for absence in session.scalars(select(Absence).where(Absence.cancelled_at.is_(None))):
            end_absence(session, absence)
        session.commit()
    context = browser.new_context(
        base_url=live_server.base_url, viewport={"width": 390, "height": 844}, locale="de-DE"
    )
    page = context.new_page()
    _login(page, "demo-mieter", live_server.admin_password)
    page.goto("/app/zeit/wochenplaene")
    _settle(page)
    field = page.locator("[data-testid=absence] input[type=date]")
    field.fill("2030-01-10")
    assert _leaving_asks(page)
    expect(field).to_have_value("2030-01-10")
    context.close()


def _change_controller_use(page: Page) -> None:
    """Pick a use for the first field that differs from the stored one."""
    select = page.locator("[data-testid=channel-read] select").first
    current = select.input_value()
    values = select.locator("option").evaluate_all("o => o.map((e) => e.value)")
    select.select_option(next(value for value in values if value != current))


def test_unsaved_controller_choice_asks_first(signed_in: Page) -> None:
    signed_in.goto("/app/geraete/bediengeraete")
    _settle(signed_in)
    _change_controller_use(signed_in)
    assert _leaving_asks(signed_in)


def test_unsaved_key_assignment_asks_first(signed_in: Page) -> None:
    signed_in.goto("/app/geraete/bediengeraete")
    _settle(signed_in)
    binding = signed_in.get_by_test_id("binding").first
    step = binding.get_by_label("Schrittweite (K)")
    command = binding.get_by_label("Aktion")
    stored = command.input_value()
    command.select_option("")
    assert _leaving_asks(signed_in)
    command.select_option(stored)
    assert not _leaving_asks(signed_in)
    # "Leaving" without a question really left, so open the page again.
    signed_in.goto("/app/geraete/bediengeraete")
    _settle(signed_in)
    step.fill("1")
    assert _leaving_asks(signed_in)
    binding.get_by_role("button", name="Übernehmen").click()
    expect(binding).to_contain_text("Tastenbelegung übernommen.")
    assert not _leaving_asks(signed_in)


@pytest.mark.skipif(not os.environ.get("HIG_SHOTS"), reason="set HIG_SHOTS to a directory")
@pytest.mark.parametrize("scheme", ["light", "dark"])
@pytest.mark.parametrize("size", list(EVIDENCE_SIZES))
def test_capture_evidence(
    browser: Browser, live_server: LiveServer, demo: dict, size: str, scheme: str
) -> None:
    """Pictures of the changed views, uploaded by CI; the assertions live in the tests above."""
    out = Path(os.environ["HIG_SHOTS"])
    out.mkdir(parents=True, exist_ok=True)
    width, height = EVIDENCE_SIZES[size]
    context = browser.new_context(
        base_url=live_server.base_url,
        viewport={"width": width, "height": height},
        locale="de-DE",
        color_scheme=scheme,
        reduced_motion="reduce",
    )
    page = context.new_page()
    _login(page, live_server.admin_username, live_server.admin_password)

    def shot(name: str) -> None:
        page.wait_for_timeout(300)
        full = name.startswith("large-")
        page.screenshot(path=out / f"{name}-{size}-{scheme}.png", full_page=full)

    for path in PAGES:
        page.goto(path.format_map(demo))
        _settle(page)
        page.add_style_tag(content="html { font-size: 200% !important }")
        name = path.split("?")[0].removeprefix("/app/").strip("/").replace("/", "-")
        shot("large-" + (name.replace("{zone_bad}", "bad") or "overview"))
    page.goto("/app/uebersicht/raeume")
    _settle(page)
    page.get_by_role("button", name="Raum anlegen").first.click()
    shot("dialog")
    # B3: the question itself is the browser's own box and cannot be photographed.
    page.goto("/app/geraete/bediengeraete")
    _settle(page)
    _change_controller_use(page)
    page.get_by_test_id("unsaved").first.scroll_into_view_if_needed()
    shot("unsaved-form")
    context.close()
