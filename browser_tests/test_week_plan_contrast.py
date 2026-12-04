"""Wochenplan: Die Vorschau „Besetzt“ beim Verschieben bleibt über jedem Block lesbar.

Kreuzreview Runde 6, Befund 1: Die Vorschau legt `bg-destructive/20` über bereits farbige Blöcke.
Mit dem Token `--destructive-ink` fiel der Kontrast der Beschriftung hell über einem kalten Block
auf rund 1,39:1 (dunkel 2,03:1). Gemessen wird im echten Browser, während die Geste läuft: Was
unter der Mitte der Beschriftung liegt (Spur, Block), wird in Zeichenreihenfolge auf einer Canvas
übereinandergelegt, darauf die Vorschau, die Beschriftung und deren Textfarbe (WCAG 1.4.3, 4,5:1).
Die Blöcke liegen an beiden Enden der Farbskala (15 °C ganz kalt, 23 °C ganz warm), alle anderen
Blockfarben sind Mischungen dazwischen.
"""

from __future__ import annotations

from collections.abc import Iterator
from decimal import Decimal
from typing import Literal

import pytest
from playwright.sync_api import Browser, Page, expect

from browser_tests.conftest import sign_in
from browser_tests.live_server import LiveServer, _live_server
from browser_tests.seed import _builtin_mode, create_schedule_zone
from thermoctl.db.models.schedule import SchedulePoint

pytestmark = pytest.mark.browser


@pytest.fixture(scope="module")
def live_server() -> Iterator[LiveServer]:
    """Eigener Server mit genau einem Raum: Der Wochenplan zeigt dann diesen Plan."""
    yield from _live_server("")


@pytest.fixture(scope="module")
def plan(live_server: LiveServer) -> None:
    """Montag: 06–08 warm (verschiebbar), 08–18 kalt, 18–22 warm, ab 22 kalt."""
    with live_server.session() as session:
        zone = create_schedule_zone(
            session, "Kontrast-Raum",
            day_temperature=Decimal("23.0"), night_temperature=Decimal("15.0"),
        )
        tag = _builtin_mode(session, "tag")
        nacht = _builtin_mode(session, "nacht")
        session.add(SchedulePoint(
            zone_id=zone.id, weekday=1, minute_of_day=8 * 60, setpoint_mode_id=nacht.id
        ))
        session.add(SchedulePoint(
            zone_id=zone.id, weekday=1, minute_of_day=18 * 60, setpoint_mode_id=tag.id
        ))
        session.commit()


# Alles, was unter der Mitte der Beschriftung liegt, von unten nach oben; die Vorschau selbst
# (`pointer-events: none`) zählt `elementsFromPoint` nicht mit, sie kommt danach obendrauf.
_OVERLAY_CONTRAST = """(label) => {
    const ghost = label.closest('[data-testid=gesture-ghost]');
    const r = label.getBoundingClientRect();
    const below = document.elementsFromPoint(r.left + r.width / 2, r.top + r.height / 2).reverse();
    const canvas = document.createElement('canvas');
    canvas.width = canvas.height = 1;
    const ctx = canvas.getContext('2d', { willReadFrequently: true });
    ctx.fillStyle = '#ffffff';
    ctx.fillRect(0, 0, 1, 1);
    for (const n of [...below, ghost, label]) {
        ctx.fillStyle = getComputedStyle(n).backgroundColor;
        ctx.fillRect(0, 0, 1, 1);
    }
    const px = () => [...ctx.getImageData(0, 0, 1, 1).data].slice(0, 3);
    const bg = px();
    ctx.fillStyle = getComputedStyle(label).color;
    ctx.fillRect(0, 0, 1, 1);
    const fg = px();
    const lum = (rgb) => {
        const [r, g, b] = rgb.map((v) => v / 255)
            .map((v) => (v <= .04045 ? v / 12.92 : ((v + .055) / 1.055) ** 2.4));
        return .2126 * r + .7152 * g + .0722 * b;
    };
    const a = lum(fg);
    const b = lum(bg);
    const block = below.find((n) => n.style?.background?.includes('color-mix'));
    return {
        contrast: (Math.max(a, b) + .05) / (Math.min(a, b) + .05),
        fg: fg.join(','), bg: bg.join(','),
        block: block ? getComputedStyle(block).backgroundColor : null,
    };
}"""


def _x(page: Page, minute: int) -> float:
    box = page.locator('[data-track="1"]').bounding_box()
    assert box is not None
    return box["x"] + box["width"] * minute / 1440


def _drag_and_measure(page: Page, to_start: int, *, occupied: bool = True) -> dict[str, object]:
    """Den warmen Block 06–08 am Griffpunkt 07:00 fassen und so ziehen, dass er um `to_start`
    beginnt; bei laufender Geste messen, dann mit Escape abbrechen (nichts wird gespeichert)."""
    track = page.locator('[data-track="1"]').bounding_box()
    assert track is not None
    y = track["y"] + track["height"] / 2
    page.mouse.move(_x(page, 7 * 60), y)
    page.mouse.down()
    page.mouse.move(_x(page, to_start + 60), y, steps=8)
    ghost = page.get_by_test_id("gesture-ghost")
    expect(ghost).to_have_attribute("data-valid", "false" if occupied else "true")
    if occupied:
        expect(ghost).to_have_text("Besetzt")
    result: dict[str, object] = ghost.locator("span").evaluate(_OVERLAY_CONTRAST)
    page.keyboard.press("Escape")
    page.mouse.up()
    expect(ghost).to_have_count(0)
    return result


@pytest.mark.parametrize("scheme", ["light", "dark"])
@pytest.mark.usefixtures("plan")
def test_occupied_preview_label_is_readable_over_cold_and_warm_blocks(
    browser: Browser, live_server: LiveServer, scheme: Literal["light", "dark"]
) -> None:
    context = browser.new_context(
        base_url=live_server.base_url,
        color_scheme=scheme,
        viewport={"width": 1280, "height": 900},
    )
    try:
        page = context.new_page()
        sign_in(page, "/login", live_server.admin_username, live_server.admin_password)
        page.goto("/app/zeit/wochenplaene")
        expect(page.locator('[data-block="1-360-480"]')).to_be_visible()
        # 16:30–18:30: Mitte 17:30 über dem kalten Block 08–18. 17:45–19:45: Mitte 18:45 über dem
        # warmen Block 18–22. Beide Formen enthalten den Beginn 18:00, sind also „Besetzt“.
        cold = _drag_and_measure(page, 16 * 60 + 30)
        warm = _drag_and_measure(page, 17 * 60 + 45)
        assert cold["block"] and warm["block"] and cold["block"] != warm["block"], (cold, warm)
        # Gültige Vorschau (Uhrzeit) über demselben kalten Block: 10:00–12:00, dort beginnt nichts.
        valid = _drag_and_measure(page, 10 * 60, occupied=False)
        assert valid["block"] == cold["block"], (valid, cold)
        measured = {"kalt": cold, "warm": warm, "gültig": valid}
        low = {k: v for k, v in measured.items() if float(v["contrast"]) < 4.5}  # type: ignore[arg-type]
        assert low == {}, measured
    finally:
        context.close()
