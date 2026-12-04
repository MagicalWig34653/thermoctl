"""Schaltflächen der Art „destructive“ bleiben lesbar, auch unter dem Mauszeiger.

Kreuzreview Runde 6, Befund 4: Dunkel lag die Beschriftung beim Überfahren
(`dark:hover:bg-destructive/30` auf `bg-card`) bei rund 4,40:1, etwa bei „Trennen“ in der
Gerätekarte. Gemessen wird im echten Browser an „Sperren“ in der Personenverwaltung (dieselbe
Knopfart auf derselben Kartenfläche `bg-card`), hell und dunkel, in Ruhe und beim Überfahren.
Der Kontrast ist der sichtbare: Hintergründe aller Vorfahren und des Knopfs werden auf einer
Canvas übereinandergelegt, darauf die Textfarbe (WCAG 1.4.3, normaler Text: 4,5:1).
"""

from __future__ import annotations

from typing import Literal

import pytest
from playwright.sync_api import Browser, expect

from browser_tests.conftest import sign_in
from browser_tests.live_server import LiveServer

pytestmark = pytest.mark.browser

_TEXT_CONTRAST = """(e) => {
    const canvas = document.createElement('canvas');
    canvas.width = canvas.height = 1;
    const ctx = canvas.getContext('2d', { willReadFrequently: true });
    const chain = [];
    for (let n = e; n; n = n.parentElement) chain.unshift(n);
    ctx.fillStyle = '#ffffff';
    ctx.fillRect(0, 0, 1, 1);
    for (const n of chain) {
        ctx.fillStyle = getComputedStyle(n).backgroundColor;
        ctx.fillRect(0, 0, 1, 1);
    }
    const px = () => [...ctx.getImageData(0, 0, 1, 1).data].slice(0, 3);
    const bg = px();
    ctx.fillStyle = getComputedStyle(e).color;
    ctx.fillRect(0, 0, 1, 1);
    const fg = px();
    const lum = (rgb) => {
        const [r, g, b] = rgb.map((v) => v / 255)
            .map((v) => (v <= .04045 ? v / 12.92 : ((v + .055) / 1.055) ** 2.4));
        return .2126 * r + .7152 * g + .0722 * b;
    };
    const a = lum(fg);
    const b = lum(bg);
    return {
        contrast: (Math.max(a, b) + .05) / (Math.min(a, b) + .05),
        fg: fg.join(','), bg: bg.join(','), background: getComputedStyle(e).backgroundColor,
    };
}"""


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_destructive_button_text_stays_readable_at_rest_and_on_hover(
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
        page.goto("/app/personen/rechte")
        row = page.locator(
            f'[data-testid="user-row"][data-username="{live_server.admin_username}"]'
        )
        button = row.get_by_role("button", name="Sperren")
        expect(button).to_be_visible()
        assert "bg-card" in (row.get_attribute("class") or "")

        page.mouse.move(0, 0)
        page.wait_for_timeout(300)  # `transition-all` des Knopfs abwarten
        rest = button.evaluate(_TEXT_CONTRAST)
        button.hover()
        page.wait_for_timeout(300)
        hover = button.evaluate(_TEXT_CONTRAST)
        assert hover["background"] != rest["background"], (rest, hover)  # Überfahren wirkt
        assert rest["contrast"] >= 4.5, rest
        assert hover["contrast"] >= 4.5, hover
    finally:
        context.close()
