"""Interaction evidence for the HIG audit: dialogs, keyboard focus, 200 % text, form feedback.

Audit tooling only (card 17020DE0), never merged into the product.
"""

# ruff: noqa: E501 -- audit script, long inline selectors and page script
from __future__ import annotations

import json
import re
import sys
from contextlib import closing
from pathlib import Path

from playwright.sync_api import sync_playwright

from browser_tests.live_server import _live_server
from tools.hig_audit.capture import MEASURE, new_context, settle, shoot
from tools.screenshot_seed import seed_demo
from tools.screenshots import _login

FOCUS = r"""() => { const e = document.activeElement; const s = getComputedStyle(e);
  return {tag: e.tagName, name: (e.getAttribute('aria-label') || e.innerText || e.id || '').trim().slice(0,40),
    outline: s.outlineStyle + ' ' + s.outlineWidth, shadow: s.boxShadow === 'none' ? '' : 'shadow',
    in_dialog: !!e.closest('[role=dialog],[role=alertdialog]')}; }"""

DIALOGS = {
    "appearance": ("/app/", "^Darstellung"),
    "room-create": ("/app/uebersicht/raeume", "Raum (anlegen|hinzufügen)|Neuer Raum"),
    "room-delete": ("/app/raeume/{zone_bad}", "^Löschen"),
    "user-create": ("/app/personen/rechte", "Benutzer anlegen"),
    "token-create": ("/app/personen/tokens", "Token (anlegen|erstellen|erzeugen)|Neuer Token"),
    "drawer": ("/app/", "Navigation|Seitenleiste|Menü|Sidebar"),
}


def open_dialog(page, label: str) -> str:
    button = page.get_by_role("button", name=re.compile(label, re.I)).first
    button.click(timeout=4000)
    page.wait_for_timeout(500)
    return button.evaluate("e => e.getAttribute('aria-label') || e.innerText").strip()


def dialogs(browser, server, paths, auth, out: Path, log: dict) -> None:
    for size, scheme in (("phone", "light"), ("phone", "dark"), ("desk", "light")):
        context = new_context(browser, server.base_url, size, scheme, auth)
        for key, (url, label) in DIALOGS.items():
            if key == "drawer" and size == "desk":
                continue
            stem = f"dialog/{key}--{size}-{scheme}"
            page = context.new_page()
            try:
                page.goto(url.format_map(paths))
                settle(page)
                trigger = open_dialog(page, label)
                (out / "dialog").mkdir(exist_ok=True)
                page.screenshot(path=str(out / f"{stem}.png"), animations="disabled")
                entry = page.evaluate(MEASURE) | {"trigger": trigger, "focus_open": page.evaluate(FOCUS)}
                entry["dialog_count"] = page.locator("[role=dialog],[role=alertdialog]").count()
                page.keyboard.press("Tab")
                entry["focus_tab"] = page.evaluate(FOCUS)
                page.keyboard.press("Escape")
                page.wait_for_timeout(400)
                entry["open_after_escape"] = page.locator("[role=dialog],[role=alertdialog]").count()
                entry["focus_after_escape"] = page.evaluate(FOCUS)
                log[stem] = entry
            except Exception as exc:  # noqa: BLE001
                log[stem] = {"failed": str(exc)[:300]}
            page.close()
        context.close()


def keyboard(browser, server, paths, auth, out: Path, log: dict) -> None:
    for scheme in ("light", "dark"):
        context = new_context(browser, server.base_url, "desk", scheme, auth)
        for key, url in (("home", "/app/"), ("room", "/app/raeume/{zone_bad}"),
                         ("schedule", "/app/zeit/wochenplaene?zone={zone_bad}")):
            page = context.new_page()
            page.goto(url.format_map(paths))
            settle(page)
            steps = []
            for index in range(30):
                page.keyboard.press("Tab")
                steps.append(page.evaluate(FOCUS))
                if index in (0, 2, 14, 22):
                    (out / "focus").mkdir(exist_ok=True)
                    page.screenshot(path=str(out / f"focus/{key}--desk-{scheme}-{index + 1}.png"))
            log[f"focus/{key}--{scheme}"] = steps
            page.close()
        context.close()


def large_text(browser, server, paths, auth, out: Path, log: dict) -> None:
    urls = {"home": "/app/", "room": "/app/raeume/{zone_bad}",
            "schedule": "/app/zeit/wochenplaene?zone={zone_bad}", "history": "/app/auswertung/verlauf",
            "users": "/app/personen/rechte", "operations": "/app/system/betrieb",
            "devices": "/app/geraete/liste", "account": "/app/konto"}
    for size in ("phone", "desk"):
        context = new_context(browser, server.base_url, size, "light", auth)
        for key, url in urls.items():
            page = context.new_page()
            stem = f"text200/{key}--{size}"
            try:
                page.goto(url.format_map(paths))
                settle(page)
                page.evaluate("document.documentElement.style.fontSize = '200%'")
                page.wait_for_timeout(400)
                shoot(page, out / f"{stem}.png")
                log[stem] = page.evaluate(MEASURE)
            except Exception as exc:  # noqa: BLE001
                log[stem] = {"failed": str(exc)[:300]}
            page.close()
        context.close()


def forms(browser, server, paths, auth, out: Path, log: dict) -> None:
    (out / "forms").mkdir(exist_ok=True)

    def record(page, name: str) -> None:
        page.screenshot(path=str(out / f"forms/{name}.png"), animations="disabled")
        log[f"forms/{name}"] = {"url": page.url.replace(server.base_url, ""),
                                "text": page.locator("body").inner_text()[:900]}

    # Wrong password at sign-in.
    context = new_context(browser, server.base_url, "phone", "light")
    page = context.new_page()
    page.goto("/app/login")
    settle(page)
    page.locator("input").first.fill("demo-verwaltung")
    page.locator("input[type=password]").fill("wrong-password-123")
    page.keyboard.press("Enter")
    page.wait_for_timeout(1500)
    record(page, "login-wrong")
    context.close()

    # Unsaved input, then leaving the page; and an empty required submit.
    context = new_context(browser, server.base_url, "phone", "light", auth)
    page = context.new_page()
    prompts: list[str] = []
    page.on("dialog", lambda d: (prompts.append(d.message), d.dismiss()))
    page.goto("/app/heizung/regelvorgaben")
    settle(page)
    field = page.locator("main input").first
    before = field.input_value()
    field.fill("17")
    record(page, "defaults-dirty")
    page.get_by_role("button", name=re.compile("Navigation|Seitenleiste|Menü|Sidebar", re.I)).first.click()
    page.get_by_role("link", name=re.compile("Konto")).first.click()
    page.wait_for_timeout(800)
    record(page, "defaults-left")
    log["forms/defaults-left"].update(prompts=prompts, before=before)
    page.goto("/app/konto")
    settle(page)
    page.get_by_role("button", name="Passwort ändern").click()
    page.wait_for_timeout(600)
    record(page, "password-empty")
    context.close()


def main() -> None:
    out = Path(sys.argv[1]).resolve()
    out.mkdir(parents=True, exist_ok=True)
    log: dict = {}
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
            for step in (dialogs, keyboard, large_text, forms):
                try:
                    step(browser, server, paths, auth, out, log)
                except Exception as exc:  # noqa: BLE001
                    log[f"{step.__name__}/failed"] = str(exc)[:300]
                (out / "interact.json").write_text(json.dumps(log, ensure_ascii=False, indent=1))
                print(step.__name__, "done", flush=True)
        browser.close()


if __name__ == "__main__":
    main()
