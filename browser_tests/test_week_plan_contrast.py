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
from playwright.sync_api import Browser, Page, Route, expect

from browser_tests.conftest import sign_in
from browser_tests.live_server import LiveServer, _live_server
from browser_tests.seed import _builtin_mode, create_schedule_zone
from tests.helpers import create_zone
from thermoctl.db.models.schedule import SchedulePoint

pytestmark = pytest.mark.browser


@pytest.fixture(scope="module")
def live_server() -> Iterator[LiveServer]:
    """Eigener Server mit genau einem Raum: Der Wochenplan zeigt dann diesen Plan."""
    yield from _live_server("")


@pytest.fixture(scope="module")
def plan(live_server: LiveServer) -> dict[str, int]:
    """„Kontrast-Raum“, Montag: 06–08 warm (verschiebbar), 08–18 kalt, 18–22 warm, ab 22 kalt.
    „Leer-Raum“: noch kein Plan, die Spuren sind leer (so sieht die erste neue Zeit aus)."""
    with live_server.session() as session:
        zone = create_schedule_zone(
            session,
            "Kontrast-Raum",
            day_temperature=Decimal("23.0"),
            night_temperature=Decimal("15.0"),
        )
        tag = _builtin_mode(session, "tag")
        nacht = _builtin_mode(session, "nacht")
        session.add(
            SchedulePoint(
                zone_id=zone.id, weekday=1, minute_of_day=8 * 60, setpoint_mode_id=nacht.id
            )
        )
        session.add(
            SchedulePoint(
                zone_id=zone.id, weekday=1, minute_of_day=18 * 60, setpoint_mode_id=tag.id
            )
        )
        empty = create_zone(session, "Leer-Raum")
        session.commit()
        return {"plan": zone.id, "empty": empty.id}


# Alles, was unter der Mitte der Beschriftung liegt, von unten nach oben; die Vorschau selbst
# (`pointer-events: none`) zählt `elementsFromPoint` nicht mit, sie kommt danach obendrauf, und zwar
# wie im Browser als Gruppe: erst ihr Inhalt (Grund, Ebenen vor der Beschriftung, Beschriftung)
# auf eigener Fläche, dann diese Fläche mit der Deckkraft der Vorschau über den Plan. Läuft eine
# Animation (`animate-pulse` beim Speichern), wird sie angehalten und über eine ganze Periode
# abgetastet; gemeldet wird der schlechteste Zeitpunkt.
_OVERLAY_CONTRAST = """(label) => {
    const ghost = label.closest('[data-testid=gesture-ghost], [data-testid=pending-ghost]');
    const r = label.getBoundingClientRect();
    const x = r.left + r.width / 2;
    const y = r.top + r.height / 2;
    const below = document.elementsFromPoint(x, y).reverse();
    const inside = (n) => {
        const b = n.getBoundingClientRect();
        return x >= b.left && x <= b.right && y >= b.top && y <= b.bottom;
    };
    const layers = [ghost, ...ghost.querySelectorAll('*')].filter((n) => inside(n) && (
        n === ghost || n === label || n.contains(label)
        || (n.compareDocumentPosition(label) & Node.DOCUMENT_POSITION_FOLLOWING)
    ));
    const opacity = (n, stop) => {
        let o = 1;
        for (let m = n; m && m !== stop; m = m.parentElement) {
            o *= parseFloat(getComputedStyle(m).opacity);
        }
        return o;
    };
    const pixel = () => {
        const c = document.createElement('canvas');
        c.width = c.height = 1;
        return [c, c.getContext('2d', { willReadFrequently: true })];
    };
    const fill = (ctx, color, alpha) => {
        ctx.globalAlpha = alpha;
        ctx.fillStyle = color;
        ctx.fillRect(0, 0, 1, 1);
        ctx.globalAlpha = 1;
    };
    const lum = (rgb) => {
        const [r, g, b] = rgb.map((v) => v / 255)
            .map((v) => (v <= .04045 ? v / 12.92 : ((v + .055) / 1.055) ** 2.4));
        return .2126 * r + .7152 * g + .0722 * b;
    };
    const measure = () => {
        const [base, bctx] = pixel();
        fill(bctx, '#ffffff', 1);
        for (const n of below) fill(bctx, getComputedStyle(n).backgroundColor, opacity(n, null));
        const [group, gctx] = pixel();
        for (const n of layers) fill(gctx, getComputedStyle(n).backgroundColor, opacity(n, ghost));
        const [text, tctx] = pixel();
        tctx.drawImage(group, 0, 0);
        fill(tctx, getComputedStyle(label).color, opacity(label, ghost));
        const seen = (layer) => {
            const [out, octx] = pixel();
            octx.drawImage(base, 0, 0);
            octx.globalAlpha = opacity(ghost, null);
            octx.drawImage(layer, 0, 0);
            return [...octx.getImageData(0, 0, 1, 1).data].slice(0, 3);
        };
        const bg = seen(group);
        const fg = seen(text);
        const a = lum(fg);
        const b = lum(bg);
        return {
            contrast: (Math.max(a, b) + .05) / (Math.min(a, b) + .05),
            fg: fg.join(','), bg: bg.join(','), opacity: opacity(label, null),
        };
    };
    const block = below.find((n) => n.style?.background?.includes('color-mix'));
    const animations = ghost.getAnimations({ subtree: true });
    let worst = measure();
    if (animations.length) {
        animations.forEach((a) => a.pause());
        const period = Math.max(
            ...animations.map((a) => Number(a.effect.getComputedTiming().duration)),
        );
        for (let t = 0; t <= period; t += period / 40) {
            animations.forEach((a) => { a.currentTime = t; });
            const m = measure();
            if (m.contrast < worst.contrast) worst = { ...m, at: t };
        }
        animations.forEach((a) => a.play());
    }
    return {
        ...worst, animated: animations.length > 0,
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
def test_occupied_preview_label_is_readable_over_cold_and_warm_blocks(
    browser: Browser,
    live_server: LiveServer,
    plan: dict[str, int],
    scheme: Literal["light", "dark"],
) -> None:
    context = browser.new_context(
        base_url=live_server.base_url,
        color_scheme=scheme,
        viewport={"width": 1280, "height": 900},
    )
    try:
        page = context.new_page()
        sign_in(page, "/login", live_server.admin_username, live_server.admin_password)
        page.goto(f"/app/zeit/wochenplaene?zone={plan['plan']}")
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


def _hold_saves(page: Page) -> list[Route]:
    """Schreibaufrufe an den Plan bleiben hängen: Der Ghost „Wird gespeichert“ steht, bis der Test
    sie abbricht (abgebrochen statt durchgelassen: Der Plan bleibt für den nächsten Lauf gleich)."""
    held: list[Route] = []

    def handle(route: Route) -> None:
        if route.request.method in ("POST", "PUT"):
            held.append(route)
        else:
            route.continue_()

    page.route("**/ui-api/schedule/**", handle)
    return held


def _measure_saving(page: Page, held: list[Route]) -> dict[str, object]:
    ghost = page.get_by_test_id("pending-ghost")
    label = ghost.get_by_text("Wird gespeichert", exact=True)
    expect(label).to_be_visible()
    assert len(held) == 1, [r.request.url for r in held]
    result: dict[str, object] = label.evaluate(_OVERLAY_CONTRAST)
    held.pop().abort()
    expect(ghost).to_have_count(0)
    return result


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_saving_ghost_label_stays_readable_through_the_whole_pulse(
    browser: Browser,
    live_server: LiveServer,
    plan: dict[str, int],
    scheme: Literal["light", "dark"],
) -> None:
    """Kreuzreview Runde 6, Nachprüfung Befund 2: „Wird gespeichert“ pulsiert (`animate-pulse`).
    Pulsiert die ganze Vorschau samt Beschriftung, fällt der Text bei halber Deckkraft über einer
    leeren hellen Spur auf rund 3,8:1. Gemessen wird über eine ganze Periode, über der leeren Spur
    (erste neue Zeit) und über einem kalten Block (Verschieben)."""
    context = browser.new_context(
        base_url=live_server.base_url,
        color_scheme=scheme,
        viewport={"width": 1280, "height": 900},
    )
    try:
        page = context.new_page()
        sign_in(page, "/login", live_server.admin_username, live_server.admin_password)
        held = _hold_saves(page)

        # Erste Zeit im leeren Plan: auf der Montagsspur von 10:00 bis 12:00 ziehen.
        page.goto(f"/app/zeit/wochenplaene?zone={plan['empty']}")
        track = page.locator('[data-track="1"]')
        expect(track).to_be_visible()
        expect(page.locator("[data-block]")).to_have_count(0)
        box = track.bounding_box()
        assert box is not None
        y = box["y"] + box["height"] / 2
        page.mouse.move(_x(page, 10 * 60), y)
        page.mouse.down()
        page.mouse.move(_x(page, 12 * 60), y, steps=8)
        page.mouse.up()
        empty = _measure_saving(page, held)
        assert empty["block"] is None, empty

        # Verschieben: der warme Block 06–08 nach 10:00–12:00, über den kalten Block 08–18.
        page.goto(f"/app/zeit/wochenplaene?zone={plan['plan']}")
        expect(page.locator('[data-block="1-360-480"]')).to_be_visible()
        page.mouse.move(_x(page, 7 * 60), y)
        page.mouse.down()
        page.mouse.move(_x(page, 11 * 60), y, steps=8)
        page.mouse.up()
        cold = _measure_saving(page, held)
        assert cold["block"] is not None, cold

        measured = {"leere Spur": empty, "kalter Block": cold}
        low = {k: v for k, v in measured.items() if float(v["contrast"]) < 4.5}  # type: ignore[arg-type]
        assert low == {}, measured
    finally:
        context.close()
