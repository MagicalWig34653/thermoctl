"""Second pass of the HIG audit: page parts below the first pass' height cap, lazy charts,
and the contrast of dialog text in front of translucent dialog surfaces.

Audit tooling only (card 17020DE0), never merged into the product.
"""

# ruff: noqa: E501 -- audit script, long inline page scripts
from __future__ import annotations

import json
import sys
from contextlib import closing
from io import BytesIO
from pathlib import Path

from PIL import Image
from playwright.sync_api import sync_playwright

from browser_tests.live_server import _live_server
from tools.hig_audit.capture import MAX_HEIGHT, PAGES, SCHEMES, new_context, settle, sheet
from tools.hig_audit.interact import DIALOGS, open_dialog
from tools.screenshot_seed import seed_demo
from tools.screenshots import _login

SLICE = 1400
PENDING = "Verlauf wird geladen"

# Secondary text of the open dialog: colour and rectangle of every leaf text node.
TEXTS = r"""() => { const d = document.querySelector('[role=dialog],[role=alertdialog]');
  const c = document.createElement('canvas'); c.width = c.height = 1; const x = c.getContext('2d', {willReadFrequently: true});
  return [...d.querySelectorAll('p, label, small, h2, span')].filter(e => !e.children.length && e.innerText.trim()).map((e, i) => {
    const s = getComputedStyle(e); x.clearRect(0,0,1,1); x.fillStyle = s.color; x.fillRect(0,0,1,1);
    const r = e.getBoundingClientRect(); e.dataset.hig = i;
    return {text: e.innerText.trim().slice(0,60), size: parseFloat(s.fontSize), color: [...x.getImageData(0,0,1,1).data],
      box: [r.left, r.top, r.right, r.bottom]}; }); }"""


def luminance(rgb) -> float:
    def channel(v: float) -> float:
        v /= 255
        return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4

    return 0.2126 * channel(rgb[0]) + 0.7152 * channel(rgb[1]) + 0.0722 * channel(rgb[2])


def scroll_through(page) -> None:
    """Visit every screenful so lazily loaded cards start loading, then return to the top."""
    step = page.viewport_size["height"] // 2
    y = 0
    while y < page.evaluate("document.documentElement.scrollHeight"):
        page.evaluate(f"window.scrollTo(0, {y})")
        page.wait_for_timeout(120)
        y += step
    settle(page)
    page.evaluate("window.scrollTo(0, 0)")
    page.wait_for_timeout(300)


def tall_pages(browser, server, paths, auth, out: Path, log: dict, variants) -> None:
    for size, scheme, keys in variants:
        context = new_context(browser, server.base_url, size, scheme, auth)
        for key, url in ((k, PAGES[k]) for k in keys):
            page = context.new_page()
            name = f"{key}--{size}-{scheme}"
            try:
                page.goto(url.format_map(paths))
                settle(page)
                if key in ("home", "room", "history"):
                    scroll_through(page)
                height = page.evaluate("document.documentElement.scrollHeight")
                pending = page.locator(f"text={PENDING}").count()
                log[name] = {"height": height, "charts_pending": pending}
                if height > MAX_HEIGHT or key in ("home", "room", "history"):
                    (out / "tall").mkdir(exist_ok=True)
                    page.screenshot(path=str(out / f"tall/{name}.png"), full_page=True, animations="disabled")
            except Exception as exc:  # noqa: BLE001
                log[name] = {"failed": str(exc)[:300]}
            page.close()
        context.close()
        print(size, scheme, "done", flush=True)


def rest_sheets(out: Path) -> None:
    """One sheet per page and size: the part below the old cap, cut into columns."""
    groups: dict[str, list[tuple[str, Path]]] = {}
    for file in sorted((out / "tall").glob("*.png")):
        key, rest = file.stem.split("--")
        size, scheme = rest.split("-")
        image = Image.open(file)
        top = 0 if key in ("home", "room", "history") else MAX_HEIGHT - 150
        for index, y in enumerate(range(top, image.height, SLICE - 100)):
            part = out / f"parts/{file.stem}-{index}.png"
            part.parent.mkdir(exist_ok=True)
            image.crop((0, y, image.width, min(y + SLICE, image.height))).save(part)
            groups.setdefault(f"{key}-{size}", []).append((f"{scheme} from {y}px", part))
    for name, files in groups.items():
        sheet(files, out / f"sheets/{name}.jpg")


def dialog_contrast(browser, server, paths, auth, out: Path, log: dict) -> None:
    for scheme in SCHEMES:
        context = new_context(browser, server.base_url, "phone", scheme, auth)
        for key in ("appearance", "room-create", "room-delete", "user-create"):
            url, label = DIALOGS[key]
            name = f"dialog-{key}--{scheme}"
            page = context.new_page()
            try:
                page.goto(url.format_map(paths))
                settle(page)
                open_dialog(page, label)
                page.wait_for_timeout(500)
                (out / "dialogs").mkdir(exist_ok=True)
                page.screenshot(path=str(out / f"dialogs/{name}.png"), animations="disabled", scale="css")
                texts = page.evaluate(TEXTS)
                # Same frame without the glyphs: what is really painted behind each text.
                page.add_style_tag(content="[data-hig]{color:transparent!important;caret-color:transparent!important}")
                page.wait_for_timeout(300)
                bare = Image.open(BytesIO(page.screenshot(animations="disabled", scale="css"))).convert("RGB")
                rows = []
                for text in texts:
                    box = tuple(int(v) for v in text["box"])
                    pixels = list(bare.crop(box).getdata())
                    if not pixels:
                        continue
                    alpha = text["color"][3] / 255
                    ratios = []
                    for pixel in pixels:
                        front = [text["color"][i] * alpha + pixel[i] * (1 - alpha) for i in range(3)]
                        low, high = sorted((luminance(front), luminance(pixel)))
                        ratios.append((high + 0.05) / (low + 0.05))
                    ratios.sort()
                    rows.append({"text": text["text"], "size": text["size"], "box": box,
                                 "worst5pct": round(ratios[len(ratios) // 20], 2), "median": round(ratios[len(ratios) // 2], 2)})
                log[name] = rows
            except Exception as exc:  # noqa: BLE001
                log[name] = {"failed": str(exc)[:300]}
            page.close()
        context.close()


def main() -> None:
    out = Path(sys.argv[1]).resolve()
    out.mkdir(parents=True, exist_ok=True)
    log: dict[str, object] = {}
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(args=["--lang=de-DE"])
        with closing(_live_server("", admin_username="demo-verwaltung")) as gen:
            server = next(gen)
            with server.session() as session:
                paths = seed_demo(session, server.admin_password)
            context = new_context(browser, server.base_url, "desk", "light")
            _login(context.new_page(), server.admin_username, server.admin_password)
            auth = context.storage_state()
            context.close()
            dialog_contrast(browser, server, paths, auth, out, log)
            (out / "recapture.json").write_text(json.dumps(log, ensure_ascii=False, indent=1))
            # Only the large viewports: the phone shots come from the run that hit its time limit.
            cut = ("home", "room", "history", "control-defaults", "connections", "help")
            variants = [("desk", "light", cut), ("desk", "dark", cut),
                        ("tablet", "dark", ("connections", "help", "operations"))]
            tall_pages(browser, server, paths, auth, out, log, variants)
        browser.close()
    (out / "recapture.json").write_text(json.dumps(log, ensure_ascii=False, indent=1))
    rest_sheets(out)


if __name__ == "__main__":
    main()
