"""Evidence capture for the HIG audit: every page x viewport x colour scheme x state.

Audit tooling only (card 17020DE0), never merged into the product. Writes PNGs, contact
sheets and `metrics.json` (measured in the rendered page) into the output directory.
"""

# ruff: noqa: E501 -- audit script, long inline selectors and page script
from __future__ import annotations

import json
import sys
from contextlib import closing
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont
from playwright.sync_api import sync_playwright

from browser_tests.live_server import _live_server
from tools.screenshot_seed import seed_demo
from tools.screenshots import _login

SIZES = {"phone": (390, 844), "tablet": (820, 1180), "desk": (1280, 900)}
SCHEMES = ("light", "dark")
MAX_HEIGHT = 2600

PAGES = {
    "home": "/app/",
    "rooms": "/app/uebersicht/raeume",
    "room": "/app/raeume/{zone_bad}",
    "schedule": "/app/zeit/wochenplaene?zone={zone_bad}",
    "vacation": "/app/zeit/anlagenurlaub",
    "history": "/app/auswertung/verlauf",
    "events": "/app/auswertung/ereignisse",
    "wear": "/app/auswertung/verschleiss",
    "devices": "/app/geraete/liste",
    "controllers": "/app/geraete/bediengeraete",
    "plant": "/app/geraete/anlagenbild",
    "devicemap": "/app/geraete/karte",
    "zigbee": "/app/geraete/zigbee",
    "control-defaults": "/app/heizung/regelvorgaben",
    "modes": "/app/heizung/modi",
    "window": "/app/heizung/fenster",
    "emergency": "/app/heizung/notbetrieb",
    "solar": "/app/heizung/sonne",
    "outdoor": "/app/heizung/aussenfuehler",
    "operations": "/app/system/betrieb",
    "cluster": "/app/system/verbund",
    "connections": "/app/system/verbindungen",
    "notifications": "/app/system/meldungen",
    "users": "/app/personen/rechte",
    "tokens": "/app/personen/tokens",
    "kiosk-access": "/app/personen/kiosk",
    "account": "/app/konto",
    "help": "/app/hilfe",
    "area-time": "/app/zeit",
    "area-system": "/app/system",
    "notfound": "/app/gibtesnicht",
}

# Runs in the page: what a still image cannot tell reliably.
MEASURE = r"""
() => {
  const canvas = document.createElement('canvas'); canvas.width = canvas.height = 1;
  const ctx = canvas.getContext('2d', {willReadFrequently: true});
  const rgba = (c) => { ctx.clearRect(0,0,1,1); ctx.fillStyle = '#000'; ctx.fillStyle = c;
    ctx.fillRect(0,0,1,1); const d = ctx.getImageData(0,0,1,1).data; return [d[0],d[1],d[2],d[3]/255]; };
  const over = (top, under) => top.slice(0,3).map((v,i) => v*top[3] + under[i]*(1-top[3]));
  const lum = (c) => { const f = (v) => { v/=255; return v<=0.03928 ? v/12.92 : ((v+0.055)/1.055)**2.4; };
    return 0.2126*f(c[0]) + 0.7152*f(c[1]) + 0.0722*f(c[2]); };
  const background = (el) => { const stack = []; for (let n = el; n; n = n.parentElement) {
      const s = getComputedStyle(n); if (s.backgroundImage !== 'none') return null;
      const c = rgba(s.backgroundColor); if (c[3] > 0) { stack.push(c); if (c[3] >= 1) break; } }
    let base = document.documentElement.classList.contains('dark') ? [0,0,0] : [255,255,255];
    for (const c of stack.reverse()) base = over(c, base); return base; };
  const visible = (el) => { const r = el.getBoundingClientRect(); const s = getComputedStyle(el);
    return r.width > 1 && r.height > 1 && s.visibility !== 'hidden' && s.display !== 'none' && !el.closest('.sr-only,[aria-hidden="true"]'); };
  const name = (el) => (el.getAttribute('aria-label') || el.innerText || el.value || el.getAttribute('title')
    || (el.labels && el.labels[0] && el.labels[0].innerText) || el.getAttribute('placeholder') || el.id || el.tagName).toString().trim().replace(/\s+/g,' ').slice(0,60);
  const out = {contrast: [], small_text: [], targets: [], unnamed: [], truncated: [], buttons: [], headings: [],
    overflow_x: document.documentElement.scrollWidth - document.documentElement.clientWidth, title: document.title,
    text: (document.querySelector('main') || document.body).innerText.slice(0, 2500)};
  const seen = new Set();
  const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  while (walker.nextNode()) {
    const t = walker.currentNode.textContent.trim(); const el = walker.currentNode.parentElement;
    if (!t || !el || !visible(el) || ['SCRIPT','STYLE','OPTION'].includes(el.tagName)) continue;
    const s = getComputedStyle(el); const size = parseFloat(s.fontSize); const weight = parseInt(s.fontWeight);
    if (size < 12) out.small_text.push([t.slice(0,40), size]);
    if (el.closest('[disabled],[aria-disabled="true"]')) continue;
    const bg = background(el); if (!bg) continue;
    const fg = over(rgba(el instanceof SVGElement ? s.fill : s.color), bg);
    const [a,b] = [lum(fg), lum(bg)].sort((x,y) => y-x); const ratio = (a+0.05)/(b+0.05);
    const need = (size >= 24 || (size >= 19 && weight >= 700)) ? 3 : 4.5;
    if (ratio < need && !seen.has(t)) { seen.add(t); out.contrast.push([t.slice(0,40), +ratio.toFixed(2), size]); }
  }
  for (const el of document.querySelectorAll('button, a[href], input:not([type=hidden]), select, textarea, summary, [role=button], [role=switch], [role=tab], [role=checkbox], [role=radio], [role=slider]')) {
    if (!visible(el)) continue;
    const inline = el.tagName === 'A' && getComputedStyle(el).display === 'inline';
    let r = el.getBoundingClientRect();
    if (el.labels && el.labels[0] && ['checkbox','radio'].includes(el.type)) r = el.labels[0].getBoundingClientRect();
    if (!inline && (r.height < 44 || r.width < 44)) out.targets.push([name(el), Math.round(r.width), Math.round(r.height), el.tagName.toLowerCase()]);
    if (name(el) === el.tagName || name(el) === el.id) out.unnamed.push(el.outerHTML.slice(0,140));
    if (['BUTTON','SUMMARY'].includes(el.tagName)) out.buttons.push(name(el));
  }
  for (const el of document.querySelectorAll('body *')) {
    if (!visible(el) || el.children.length) continue; const s = getComputedStyle(el);
    if (s.textOverflow === 'ellipsis' && el.scrollWidth > el.clientWidth) out.truncated.push(el.innerText.slice(0,60));
  }
  for (const h of document.querySelectorAll('h1,h2,h3')) if (visible(h)) out.headings.push(h.tagName + ' ' + h.innerText.trim().slice(0,60));
  return out;
}
"""


def settle(page) -> None:
    try:
        page.wait_for_load_state("networkidle", timeout=6000)
        page.wait_for_function(
            "!document.querySelector('.animate-pulse,[data-loading],[aria-busy=\"true\"]')",
            timeout=5000,
        )
    except Exception:  # noqa: BLE001, S110 -- a page that never settles is itself evidence
        pass
    page.wait_for_timeout(250)


def shoot(page, path: Path) -> None:
    width = page.viewport_size["width"]
    height = page.evaluate("document.documentElement.scrollHeight")
    height = min(max(height, page.viewport_size["height"]), MAX_HEIGHT)
    path.parent.mkdir(parents=True, exist_ok=True)
    page.screenshot(
        path=str(path),
        full_page=True,
        clip={"x": 0, "y": 0, "width": width, "height": height},
        animations="disabled",
    )


def new_context(browser, base_url, size, scheme, state=None, **extra):
    width, height = SIZES[size]
    return browser.new_context(
        base_url=base_url,
        viewport={"width": width, "height": height},
        color_scheme=scheme,
        has_touch=size != "desk",
        is_mobile=size == "phone",
        locale="de-DE",
        timezone_id="Europe/Berlin",
        reduced_motion="reduce",
        storage_state=state,
        **extra,
    )


def intercept(context, state: str) -> None:
    def handle(route):
        url = route.request.url
        if "/ui-api/bootstrap" in url and state in ("loading", "error"):
            return route.continue_()
        if "/kiosk-api" not in url and "/ui-api" not in url:
            return route.continue_()
        if state in ("error", "session-error"):
            return route.fulfill(status=500, body="Internal Server Error")
        if state == "offline":
            return route.abort()
        return None  # loading: never answered

    context.route("**/*-api/**", handle)


def capture(browser, server, paths, out, metrics, *, state, pages, sizes=SIZES, schemes=SCHEMES,
            auth=None):
    for size in sizes:
        for scheme in schemes:
            context = new_context(browser, server.base_url, size, scheme, auth)
            if state in ("loading", "error", "session-error", "offline"):
                intercept(context, state)
            for key, template in pages.items():
                page = context.new_page()
                errors: list[str] = []
                page.on("pageerror", lambda exc, errors=errors: errors.append(str(exc)))
                stem = f"{state}/{key}--{size}-{scheme}"
                try:
                    page.goto(template.format_map(paths), wait_until="commit")
                    if state == "loading":
                        page.wait_for_timeout(1800)
                    else:
                        settle(page)
                    shoot(page, out / f"{stem}.png")
                    metrics[stem] = page.evaluate(MEASURE) | {"errors": errors}
                except Exception as exc:  # noqa: BLE001
                    metrics[stem] = {"failed": str(exc)[:300]}
                page.close()
            context.close()
            print(state, size, scheme, "done", flush=True)


def sheet(files: list[tuple[str, Path]], target: Path) -> None:
    """Labelled side-by-side contact sheet; rows are filled up to 2500 px."""
    font = ImageFont.load_default(size=28)
    rows: list[list[tuple[str, Image.Image]]] = [[]]
    used = 0
    for label, file in files:
        if not file.exists():
            continue
        image = Image.open(file).convert("RGB")
        if used + image.width > 2600 and rows[-1]:
            rows.append([])
            used = 0
        rows[-1].append((label, image))
        used += image.width + 20
    if not rows[0]:
        return
    width = max(sum(i.width + 20 for _, i in row) for row in rows)
    height = sum(max(i.height for _, i in row) + 50 for row in rows)
    canvas = Image.new("RGB", (width, height), (255, 0, 255))
    draw = ImageDraw.Draw(canvas)
    y = 0
    for row in rows:
        x = 0
        for label, image in row:
            draw.text((x + 6, y + 8), label, fill="white", font=font)
            canvas.paste(image, (x, y + 50))
            x += image.width + 20
        y += max(i.height for _, i in row) + 50
    target.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(target, quality=82)


def sheets(out: Path, keys: list[str]) -> None:
    for key in keys:
        sheet(
            [(f"{key} full {size} {scheme}", out / f"full/{key}--{size}-{scheme}.png")
             for size in SIZES for scheme in SCHEMES],
            out / f"sheets/{key}-full.jpg",
        )
        sheet(
            [(f"{key} {state} {size} {scheme}", out / f"{state}/{key}--{size}-{scheme}.png")
             for state in ("empty", "loading", "error")
             for size, scheme in (("phone", "light"), ("desk", "dark"))],
            out / f"sheets/{key}-states.jpg",
        )


def main() -> None:
    out = Path(sys.argv[1]).resolve()
    out.mkdir(parents=True, exist_ok=True)
    metrics: dict[str, dict] = {}
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(args=["--lang=de-DE"])

        def public(server):
            capture(browser, server, {}, out, metrics, state="full",
                    pages={"setup": "/app/setup"})

        # Full: demo data.
        with closing(_live_server("", before_setup=public, admin_username="demo-verwaltung")) as gen:
            server = next(gen)
            with server.session() as session:
                paths = seed_demo(session, server.admin_password)
            auths = {}
            for user in (server.admin_username, "demo-mieter", "demo-hausdienst"):
                context = new_context(browser, server.base_url, "desk", "light")
                _login(context.new_page(), user, server.admin_password)
                auths[user] = context.storage_state()
                context.close()
            admin = auths[server.admin_username]
            capture(browser, server, paths, out, metrics, state="full",
                    pages={"login": "/app/login", "kiosk-invalid": "/kiosk/ungueltig"})
            capture(browser, server, paths, out, metrics, state="full", pages=PAGES, auth=admin)
            capture(browser, server, paths, out, metrics, state="tenant",
                    pages={k: PAGES[k] for k in ("home", "room", "schedule", "vacation", "history",
                                                 "account", "devices", "help")},
                    sizes=("phone", "desk"), auth=auths["demo-mieter"])
            capture(browser, server, paths, out, metrics, state="norights",
                    pages={k: PAGES[k] for k in ("home", "room", "vacation", "operations")},
                    sizes=("phone",), auth=auths["demo-hausdienst"])
            for state in ("loading", "error"):
                capture(browser, server, paths, out, metrics, state=state, pages=PAGES, auth=admin,
                        sizes=("phone", "desk"))
            for state in ("session-error", "offline"):
                capture(browser, server, paths, out, metrics, state=state,
                        pages={"home": "/app/"}, sizes=("phone", "desk"), auth=admin)
            for state in ("loading", "error"):
                capture(browser, server, paths, out, metrics, state=state,
                        pages={"login-state": "/app/login"}, sizes=("phone",))
            # Kiosk: redeem the token once per context, then open the two views.
            for size, (width, height) in {**SIZES, "panel": (480, 480)}.items():
                SIZES.setdefault(size, (width, height))
                for scheme in SCHEMES:
                    mode = "panel" if size in ("panel", "phone") else "tafel"
                    context = new_context(browser, server.base_url, size, scheme)
                    page = context.new_page()
                    stem = f"full/kiosk--{size}-{scheme}"
                    try:
                        page.goto("/kiosk/{plaintext}".format_map(paths))
                        page.goto(f"/app/kiosk?ansicht={mode}")
                        settle(page)
                        shoot(page, out / f"{stem}.png")
                        metrics[stem] = page.evaluate(MEASURE)
                        if mode == "panel":
                            page.locator('[data-testid="kiosk-tiles"] button').first.click()
                            page.wait_for_timeout(500)
                            stem = f"full/kiosk-detail--{size}-{scheme}"
                            shoot(page, out / f"{stem}.png")
                            metrics[stem] = page.evaluate(MEASURE)
                        for state in ("loading", "error"):
                            intercept(context, state if state == "loading" else "session-error")
                            page.goto(f"/app/kiosk?ansicht={mode}", wait_until="commit")
                            page.wait_for_timeout(1800)
                            shoot(page, out / f"{state}/kiosk--{size}-{scheme}.png")
                            context.unroute("**/*-api/**")
                    except Exception as exc:  # noqa: BLE001
                        metrics[stem] = {"failed": str(exc)[:300]}
                    context.close()
            del SIZES["panel"]

        # Empty: a freshly set-up instance without rooms or devices.
        with closing(_live_server("", admin_username="demo-verwaltung")) as gen:
            server = next(gen)
            context = new_context(browser, server.base_url, "desk", "light")
            _login(context.new_page(), server.admin_username, server.admin_password)
            admin = context.storage_state()
            context.close()
            capture(browser, server, {"zone_bad": 1}, out, metrics, state="empty", pages=PAGES,
                    auth=admin, sizes=("phone", "desk"))
        browser.close()
    (out / "metrics.json").write_text(json.dumps(metrics, ensure_ascii=False, indent=1))
    keys = ["setup", "login", "kiosk-invalid", "kiosk", "kiosk-detail", *PAGES]
    sheets(out, keys)
    for state in ("tenant", "norights", "session-error", "offline"):
        files = sorted((out / state).glob("*.png"))
        sheet([(f"{state} {f.stem}", f) for f in files if "light" in f.stem],
              out / f"sheets/_{state}.jpg")
    print("shots", len(metrics))


if __name__ == "__main__":
    main()
