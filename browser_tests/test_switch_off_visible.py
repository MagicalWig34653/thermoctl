"""U24: Der ausgeschaltete Schalter ist hell wie dunkel als „Aus“ erkennbar.

Gemessen im Dialog „Kiosk-Zugang ausstellen“: Die Spur hebt sich mit mindestens 3 : 1 von der
Dialogfläche ab (WCAG 1.4.11), und neben dem Schalter steht das Zustandswort „Aus“ bzw. „Ein“.
"""

# ruff: noqa: E501  -- Messskript im Browser: Zeilen mit JavaScript

from __future__ import annotations

from typing import Literal

import pytest
from playwright.sync_api import Browser, expect

from browser_tests.conftest import sign_in
from browser_tests.live_server import LiveServer

pytestmark = pytest.mark.browser

MIN_TRACK_CONTRAST = 3.0
# Spur gegen die erste deckende Fläche dahinter, mit der Deckkraft der Spur gemischt.
_TRACK_CONTRAST = """
(el) => {
  const cv = document.createElement('canvas'); cv.width = cv.height = 1;
  const cx = cv.getContext('2d', { willReadFrequently: true });
  const rgba = (css) => { cx.clearRect(0, 0, 1, 1); cx.fillStyle = '#000'; cx.fillStyle = css;
    cx.fillRect(0, 0, 1, 1); const d = cx.getImageData(0, 0, 1, 1).data; return [d[0], d[1], d[2], d[3] / 255]; };
  const lum = (c) => { const f = c.map((v) => { v /= 255;
    return v <= 0.03928 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4); });
    return 0.2126 * f[0] + 0.7152 * f[1] + 0.0722 * f[2]; };
  let page = [255, 255, 255];
  for (let n = el.parentElement; n; n = n.parentElement) {
    const c = rgba(getComputedStyle(n).backgroundColor); if (c[3] >= 0.99) { page = c.slice(0, 3); break; }
  }
  const t = rgba(getComputedStyle(el).backgroundColor);
  const fill = t.slice(0, 3).map((v, i) => v * t[3] + page[i] * (1 - t[3]));
  const a = lum(fill), b = lum(page);
  return (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05);
}
"""


# Knopf gegen die Spur: Die Stellung allein trägt den Zustand dort, wo kein Wort daneben steht.
_THUMB_CONTRAST = """
(el) => {
  const cv = document.createElement('canvas'); cv.width = cv.height = 1;
  const cx = cv.getContext('2d', { willReadFrequently: true });
  const rgb = (css) => { cx.clearRect(0, 0, 1, 1); cx.fillStyle = '#000'; cx.fillStyle = css;
    cx.fillRect(0, 0, 1, 1); const d = cx.getImageData(0, 0, 1, 1).data; return [d[0], d[1], d[2]]; };
  const lum = (c) => { const f = c.map((v) => { v /= 255;
    return v <= 0.03928 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4); });
    return 0.2126 * f[0] + 0.7152 * f[1] + 0.0722 * f[2]; };
  const thumb = el.querySelector('[data-slot=switch-thumb]');
  const a = lum(rgb(getComputedStyle(thumb).backgroundColor)), b = lum(rgb(getComputedStyle(el).backgroundColor));
  return (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05);
}
"""


@pytest.mark.parametrize("width", [390, 1280])
@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_a_switched_off_switch_is_recognisable(
    browser: Browser, live_server: LiveServer, scheme: Literal["light", "dark"], width: int
) -> None:
    context = browser.new_context(
        base_url=live_server.base_url,
        color_scheme=scheme,
        viewport={"width": 1280, "height": 900},
    )
    try:
        page = context.new_page()
        sign_in(page, "/login", live_server.admin_username, live_server.admin_password)
        page.set_viewport_size({"width": width, "height": 900})  # Anmeldung nur in Desktopbreite
        page.goto("/app/personen/kiosk")
        page.get_by_role("button", name="Zugang ausstellen").first.click()
        dialog = page.get_by_role("dialog", name="Kiosk-Zugang ausstellen")
        switch = dialog.get_by_role("switch", name="Das Tablett darf Sollwerte ändern")
        expect(switch).to_be_visible()
        expect(switch).not_to_be_checked()

        assert switch.evaluate(_TRACK_CONTRAST) >= MIN_TRACK_CONTRAST
        assert switch.evaluate(_THUMB_CONTRAST) >= MIN_TRACK_CONTRAST
        expect(dialog.get_by_test_id("kiosk-control-state")).to_have_text("Aus")

        switch.click()
        expect(switch).to_be_checked()
        expect(dialog.get_by_test_id("kiosk-control-state")).to_have_text("Ein")
        assert switch.evaluate(_TRACK_CONTRAST) >= MIN_TRACK_CONTRAST
    finally:
        context.close()
