"""UX-Prüfung Teil 3, S5/S6: Ladezustand, Übergang Laden -> Inhalt, Accessibility-Tree von Dialogen.

Reine Prüfung gegen eine Wegwerf-Instanz mit erfundenen Demodaten (`tools/screenshot_seed.py`),
nichts an der echten Anlage. Aufruf (Repo-Wurzel, gebautes Frontend vorausgesetzt):

    PYTHONPATH=. python tools/load_ux_evidence.py docs/ux/bilder/laden

Schreibt Bilder (JPEG, Qualität 60), `laden.json` (Übergang je Seite), `a11y.json` (Dialoge, Popover,
Kiosk, Anmeldung). Hält dazu alle `ui-api`-Aufrufe außer `bootstrap` an, nimmt den Ladezustand
auf, gibt die Aufrufe frei und misst, was von der Anzeige übrig bleibt und wie weit die Seite springt.
"""

# ruff: noqa: E501, B023  -- Prüfwerkzeug: Zeilen mit Selektoren, Closures je Schleifendurchlauf gewollt

from __future__ import annotations

import json
import os
import re
import sys
from collections import Counter
from contextlib import closing
from pathlib import Path
from urllib.parse import urlsplit

from playwright.sync_api import Page, sync_playwright

from browser_tests.live_server import _live_server
from tools.screenshot_seed import seed_demo
from tools.screenshots import _login

OUT = Path(sys.argv[1])
OUT.mkdir(parents=True, exist_ok=True)
NAMED = {
    "button",
    "link",
    "textbox",
    "combobox",
    "checkbox",
    "switch",
    "radio",
    "slider",
    "spinbutton",
    "tab",
    "menuitem",
    "img",
    "image",
    "dialog",
    "table",
    "searchbox",
}
VARIANTS = [
    ("hell", "light", (1280, 800)),
    ("dunkel", "dark", (1280, 800)),
    ("mobil-hell", "light", (390, 844)),
    ("mobil-dunkel", "dark", (390, 844)),
]
# Nur den Übergang Laden -> Inhalt der Seiten messen (U34): UX_NUR_UEBERGANG=1; optional
# UX_VARIANTEN=mobil-hell,mobil-dunkel schränkt die Varianten ein.
NUR_UEBERGANG = bool(os.environ.get("UX_NUR_UEBERGANG"))
if os.environ.get("UX_VARIANTEN"):
    VARIANTEN = set(os.environ["UX_VARIANTEN"].split(","))
    VARIANTS = [v for v in VARIANTS if v[0] in VARIANTEN]
CLS_JS = """
window.__cls = 0;
new PerformanceObserver((l) => { for (const e of l.getEntries()) if (!e.hadRecentInput) window.__cls += e.value; })
  .observe({type: 'layout-shift', buffered: true});
"""
METRIC_JS = """() => {
  const h1 = document.querySelector('h1');
  return {
    doc_height: document.documentElement.scrollHeight,
    h1_top: h1 ? Math.round(h1.getBoundingClientRect().top) : null,
    h1_text: h1 ? h1.textContent.trim() : null,
    pulse: document.querySelectorAll('.animate-pulse').length,
    busy: document.querySelectorAll('[aria-busy="true"]').length,
    status: [...document.querySelectorAll('[role=status]')].map(e => e.textContent.trim()).filter(Boolean),
    ladewort: (document.body.innerText.match(/(Lade|geladen)[^\\n]{0,40}/g) || []).slice(0, 5),
    cls: window.__cls || 0,
  };
}"""


def slug(path: str) -> str:
    return path.removeprefix("/app").strip("/").replace("/", "_").replace("?", "_") or "start"


def shot(page: Page, name: str) -> str:
    page.screenshot(path=OUT / f"{name}.jpg", type="jpeg", quality=60, animations="disabled")
    return f"{name}.jpg"


def ax(page: Page, context) -> dict:
    cdp = context.new_cdp_session(page)
    nodes = cdp.send("Accessibility.getFullAXTree")["nodes"]
    rows = []
    for n in nodes:
        if n.get("ignored"):
            continue
        role = n.get("role", {}).get("value")
        name = (n.get("name", {}).get("value") or "").strip()
        props = {p["name"]: p["value"].get("value") for p in n.get("properties", [])}
        rows.append((role, name, props, n.get("backendDOMNodeId")))
    unnamed = []
    for role, name, _props, dom in rows:
        if role in NAMED and not name:
            try:
                obj = cdp.send("DOM.resolveNode", {"backendNodeId": dom})["object"]["objectId"]
                html = cdp.send(
                    "Runtime.callFunctionOn",
                    {
                        "objectId": obj,
                        "returnByValue": True,
                        "functionDeclaration": "function(){return this.outerHTML.slice(0,220)}",
                    },
                )["result"]["value"]
            except Exception:
                html = "?"
            unnamed.append((role, html))
    dup = Counter(
        (r, n)
        for r, n, _p, _d in rows
        if r in ("button", "link", "switch", "checkbox", "combobox", "textbox") and n
    )
    cdp.detach()
    return {
        "headings": [(p.get("level"), n) for r, n, p, _ in rows if r == "heading"],
        "dialogs": [n for r, n, _p, _d in rows if r in ("dialog", "alertdialog")],
        "unnamed": unnamed,
        "dup": [(r, n, c) for (r, n), c in dup.items() if c > 1],
        "controls": sum(1 for r, _n, _p, _d in rows if r in NAMED),
    }


def release(held: list) -> None:
    """Angehaltene Anfragen freigeben (eine schon erledigte Anfrage ist kein Fehler)."""
    for r in held:
        try:
            r.continue_()
        except Exception:  # noqa: BLE001, S110
            pass


def focus_info(page: Page) -> str:
    return page.evaluate(
        "(()=>{const e=document.activeElement;if(!e)return null;"
        "return e.tagName+' role='+(e.getAttribute('role')||'')+' name='+"
        "(e.getAttribute('aria-label')||e.textContent||'').trim().slice(0,60)+' indialog='+!!e.closest('[role=dialog]')})()"
    )


with (
    sync_playwright() as pw,
    closing(_live_server("", admin_username="demo-verwaltung")) as servers,
):
    server = next(servers)
    with server.session() as s:
        ids = seed_demo(s, server.admin_password)
    browser = pw.chromium.launch(args=["--lang=de-DE"])

    def ctx(scheme="light", size=(1280, 800), state=None, touch=None):
        c = browser.new_context(
            base_url=server.base_url,
            viewport={"width": size[0], "height": size[1]},
            has_touch=size[0] < 500 if touch is None else touch,
            color_scheme=scheme,
            locale="de-DE",
            timezone_id="Europe/Berlin",
            reduced_motion="reduce",
            storage_state=state,
        )
        c.add_init_script(CLS_JS)
        return c

    c = ctx()
    page = c.new_page()
    _login(page, server.admin_username, server.admin_password)
    state = c.storage_state()
    found: set[str] = set()
    for start in [
        "/app/",
        "/app/konto",
        "/app/uebersicht/raeume",
        "/app/zeit/wochenplaene",
        "/app/auswertung/verlauf",
        "/app/geraete/liste",
        "/app/heizung/regelvorgaben",
        "/app/system/betrieb",
        "/app/personen/rechte",
    ]:
        page.goto(start, wait_until="networkidle")
        for href in page.eval_on_selector_all("a[href]", "els=>els.map(e=>e.getAttribute('href'))"):
            if href and href.startswith("/app/"):
                found.add(href.split("#")[0])
    found.add(f"/app/raeume/{ids['zone_bad']}")
    paths = sorted(
        p for p in found if "/raeume/" not in p or p.endswith(f"/raeume/{ids['zone_bad']}")
    )
    c.close()

    # ---- S5: Ladezustand und Übergang, alle Seiten, vier Varianten --------------------------------
    laden: dict = {}
    for tag, scheme, size in VARIANTS:
        c = ctx(scheme, size, state)
        for path in paths:
            page = c.new_page()
            held: list = []

            def hold(route):  # noqa: B023 - je Seite neu
                if urlsplit(route.request.url).path.endswith("/bootstrap"):
                    route.continue_()
                else:
                    held.append(route)

            page.route("**/ui-api/**", hold)
            page.goto(path, wait_until="domcontentloaded")
            page.wait_for_timeout(1500)
            before = page.evaluate(METRIC_JS)
            img = shot(page, f"{tag}-{slug(path)}")
            entry = {"held": len(held), "laden": before, "bild": img}
            if True:  # alle Varianten: Übergang messen
                release(held)
                page.unroute("**/ui-api/**")
                page.wait_for_load_state("networkidle")
                try:
                    page.wait_for_function(
                        "document.querySelectorAll('.animate-pulse,[aria-busy=\"true\"]').length===0",
                        timeout=10_000,
                    )
                except Exception:
                    entry["haengt"] = True
                page.wait_for_timeout(400)
                entry["fertig"] = page.evaluate(METRIC_JS)
                entry["bild_fertig"] = shot(page, f"fertig-{tag}-{slug(path)}")
            laden.setdefault(path, {})[tag] = entry
            page.close()
        c.close()
    (OUT / "laden.json").write_text(json.dumps(laden, indent=1, ensure_ascii=False))
    if NUR_UEBERGANG:
        sys.exit(0)

    # ---- S5: Kiosk und Anmeldung ----------------------------------------------------------------
    extra: dict = {}
    for tag, scheme, size in VARIANTS:
        touch = size[0] < 500 or True
        # Kiosk: erst einlösen (Cookie), dann mit angehaltenen kiosk-api-Aufrufen laden.
        c = ctx(scheme, size, touch=touch)
        p0 = c.new_page()
        p0.goto(f"/kiosk/{ids['plaintext']}", wait_until="networkidle")
        p0.close()
        page = c.new_page()
        held = []
        page.route("**/kiosk-api/**", lambda route: held.append(route))
        page.goto("/app/kiosk", wait_until="domcontentloaded")
        page.wait_for_timeout(1500)
        e = {
            "held": len(held),
            "laden": page.evaluate(METRIC_JS),
            "bild": shot(page, f"{tag}-kiosk"),
        }
        if True:  # alle Varianten: Übergang messen
            release(held)
            page.unroute("**/kiosk-api/**")
            page.wait_for_load_state("networkidle")
            page.wait_for_timeout(800)
            e["fertig"] = page.evaluate(METRIC_JS)
            e["bild_fertig"] = shot(page, f"fertig-{tag}-kiosk")
        extra.setdefault("kiosk", {})[tag] = e
        c.close()
        # Anmeldung: ohne Sitzung, bootstrap angehalten (Session „Lade …“), dann freigeben.
        c = ctx(scheme, size, touch=size[0] < 500)
        page = c.new_page()
        held = []
        page.route("**/ui-api/bootstrap", lambda route: held.append(route))
        page.goto("/app/login", wait_until="domcontentloaded")
        page.wait_for_timeout(1500)
        e = {
            "held": len(held),
            "laden": page.evaluate(METRIC_JS),
            "bild": shot(page, f"{tag}-anmeldung"),
        }
        if True:  # alle Varianten: Übergang messen
            release(held)
            page.unroute("**/ui-api/bootstrap")
            page.wait_for_load_state("networkidle")
            page.wait_for_timeout(800)
            e["fertig"] = page.evaluate(METRIC_JS)
            e["bild_fertig"] = shot(page, f"fertig-{tag}-anmeldung")
        extra.setdefault("anmeldung", {})[tag] = e
        c.close()
    (OUT / "laden-kiosk-anmeldung.json").write_text(json.dumps(extra, indent=1, ensure_ascii=False))

    # ---- S6: Dialoge, Popover, Kiosk, Anmeldung ----------------------------------------------------
    a11y: dict = {}

    def dialog_check(name, path, opener, c, page):
        page.goto(path, wait_until="networkidle")
        page.wait_for_timeout(400)
        trigger = opener(page)
        trigger.first.focus()
        trigger.first.click()
        page.wait_for_timeout(500)
        res = ax(page, c)
        res["fokus_nach_oeffnen"] = focus_info(page)
        res["dialog_sichtbar"] = page.locator("[role=dialog]").count()
        res["dialog_aria"] = (
            page.locator("[role=dialog]").first.aria_snapshot() if res["dialog_sichtbar"] else ""
        )
        shot(page, f"dialog-{name}")
        page.keyboard.press("Tab")
        res["fokus_nach_tab"] = focus_info(page)
        page.keyboard.press("Escape")
        page.wait_for_timeout(400)
        res["dialog_nach_esc"] = page.locator("[role=dialog]").count()
        res["fokus_nach_schliessen"] = focus_info(page)
        a11y[name] = res

    c = ctx(state=state)
    page = c.new_page()
    dialog_check(
        "benutzer-anlegen",
        "/app/personen/rechte",
        lambda p: p.get_by_role("button", name=re.compile("Benutzer anlegen")),
        c,
        page,
    )
    dialog_check(
        "kiosk-zugang-ausstellen",
        "/app/personen/kiosk",
        lambda p: p.get_by_role("button", name=re.compile("ausstellen")),
        c,
        page,
    )
    dialog_check(
        "raum-anlegen",
        "/app/uebersicht/raeume",
        lambda p: p.locator('[data-testid^="room-create"], [data-testid="room-create"]'),
        c,
        page,
    )
    # Kiosk-Dialog: Schalter „Das Tablett darf Sollwerte ändern“ benannt?
    page.goto("/app/personen/kiosk", wait_until="networkidle")
    page.get_by_role("button", name=re.compile("ausstellen")).first.click()
    page.wait_for_timeout(400)
    a11y["kiosk-zugang-ausstellen"]["schalter"] = (
        page.locator("[role=dialog]")
        .first.get_by_role("switch")
        .evaluate_all(
            "els=>els.map(e=>(e.getAttribute('aria-label')||document.querySelector('label[for=\"'+e.id+'\"]')?.textContent||e.getAttribute('aria-labelledby')||'').trim())"
        )
    )
    page.keyboard.press("Escape")
    # Hilfe-Popover (Knopf „Hilfe zu …“)
    for pfad in ("/app/heizung/fenster", "/app/uebersicht/raeume"):
        page.goto(pfad, wait_until="networkidle")
        knopf = page.get_by_role("button", name=re.compile("^Hilfe zu"))
        if knopf.count():
            knopf.first.focus()
            knopf.first.click()
            page.wait_for_timeout(500)
            res = ax(page, c)
            res["knopf"] = knopf.first.get_attribute("aria-label")
            res["fokus_nach_oeffnen"] = focus_info(page)
            res["popover"] = page.locator(
                "[role=dialog],[data-slot=popover-content],[data-popover-content]"
            ).count()
            res["aria_expanded"] = knopf.first.get_attribute("aria-expanded")
            shot(page, "popover-hilfe")
            page.keyboard.press("Escape")
            page.wait_for_timeout(300)
            res["fokus_nach_schliessen"] = focus_info(page)
            res["offen_nach_esc"] = page.locator(
                "[role=dialog],[data-slot=popover-content]"
            ).count()
            a11y["hilfe-popover"] = res
            break
    c.close()
    # Kiosk
    c = ctx(touch=True)
    p0 = c.new_page()
    p0.goto(f"/kiosk/{ids['plaintext']}", wait_until="networkidle")
    p0.close()
    page = c.new_page()
    page.goto("/app/kiosk?ansicht=panel", wait_until="networkidle")
    page.locator('[data-testid="kiosk-tiles"]').wait_for(timeout=10_000)
    page.wait_for_timeout(600)
    a11y["kiosk"] = ax(page, c) | {
        "title": page.title(),
        "aria": page.locator("body").aria_snapshot()[:2500],
    }
    tile = page.locator('[data-testid="kiosk-tiles"] button').first
    if not tile.count():
        raise RuntimeError("Kiosk: keine Kachel gefunden")
    if True:
        tile.tap()
        page.get_by_role("dialog").wait_for(state="visible", timeout=5_000)
        page.wait_for_timeout(500)
        a11y["kiosk-raumdialog"] = ax(page, c) | {
            "fokus": focus_info(page),
            "aria": page.locator("[role=dialog]").first.aria_snapshot()[:2500],
        }
        shot(page, "dialog-kiosk-raum")
        page.keyboard.press("Escape")
        a11y["kiosk-raumdialog"]["nach_esc"] = page.locator("[role=dialog]").count()
    c.close()
    # Anmeldung (leer abschicken, falsches Passwort)
    c = ctx()
    page = c.new_page()
    page.goto("/app/login", wait_until="networkidle")
    a11y["anmeldung"] = ax(page, c) | {
        "title": page.title(),
        "aria": page.locator("body").aria_snapshot()[:2000],
    }
    page.get_by_label("Benutzername").fill("demo-verwaltung")
    page.get_by_label("Passwort", exact=True).fill("falsch")
    page.get_by_role("button", name="Anmelden", exact=True).click()
    page.wait_for_timeout(1200)
    a11y["anmeldung-fehler"] = {
        "alerts": page.locator("[role=alert]").all_inner_texts(),
        "fokus": focus_info(page),
        "invalid": page.locator("[aria-invalid=true]").count(),
        "aria": page.locator("body").aria_snapshot()[:1500],
    }
    shot(page, "anmeldung-fehler")
    c.close()
    (OUT / "a11y.json").write_text(json.dumps(a11y, indent=1, ensure_ascii=False))
    browser.close()
print("ok", len(paths))
