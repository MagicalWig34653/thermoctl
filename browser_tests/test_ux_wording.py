"""Wording found in the UX review (card 6172FE77): readable access validity, no internal jargon."""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from playwright.sync_api import Page, expect
from sqlalchemy import select

from browser_tests.live_server import LiveServer
from thermoctl.db.models.identity import User
from thermoctl.domain.credentials.tokens import issue_token

pytestmark = pytest.mark.browser


def test_access_without_expiry_reads_as_a_sentence(
    admin_page: Page, live_server: LiveServer
) -> None:
    with live_server.session() as session:
        admin = session.scalars(
            select(User).where(User.username == live_server.admin_username)
        ).one()
        issue_token(session, admin, "endless-token", [("zone.read", None)], None)
        issue_token(session, admin, "endless-tablet", [("zone.read", None)], None, is_kiosk=True)
        session.commit()

    for path, row in (("tokens", "endless-token"), ("kiosk", "endless-tablet")):
        admin_page.goto(f"/app/personen/{path}")
        entry = admin_page.get_by_role("listitem").filter(has_text=row)
        expect(entry).to_contain_text("gültig unbegrenzt")
        expect(entry).not_to_contain_text("gültig bis unbegrenzt")


def test_the_retention_setting_has_no_internal_jargon(admin_page: Page) -> None:
    admin_page.goto("/app/heizung/regelvorgaben")
    expect(admin_page.get_by_label("Regelentscheidungen aufbewahren (Tage)")).to_be_visible()
    expect(admin_page.get_by_text("Schattenentscheidungen")).to_have_count(0)


def test_a_failed_page_load_claims_no_pending_change(admin_page: Page) -> None:
    admin_page.route("**/ui-api/access/**", lambda route: route.abort())
    admin_page.goto("/app/personen/tokens")
    expect(admin_page.get_by_text("Es wurde nichts geändert").first).to_be_visible()
    expect(admin_page.get_by_text("Änderung angekommen")).to_have_count(0)


def test_no_page_claims_a_pending_change_after_a_failed_load(
    admin_page: Page, live_server: LiveServer
) -> None:
    """Every page and tab, once with all data requests failing and once with only one failing."""
    claim = re.compile("Änderung (angekommen|gespeichert)")
    pages = re.findall(
        r"^  '([a-z]+/[a-z-]+)': \(\) =>",
        Path("frontend/src/lib/views/pages.ts").read_text(encoding="utf-8"),
        re.MULTILINE,
    )
    assert len(pages) > 20
    wrong: list[str] = []

    def visit(path: str, pattern: str) -> None:
        admin_page.route(
            pattern,
            lambda route: (
                route.continue_() if "/ui-api/bootstrap" in route.request.url else route.abort()
            ),
        )
        admin_page.goto(path)
        admin_page.wait_for_timeout(700)
        if admin_page.get_by_text(claim).count():
            wrong.append(f"{path} {pattern}")
        for tab in admin_page.get_by_role("tab").all():
            tab.click()
            admin_page.wait_for_timeout(300)
            if admin_page.get_by_text(claim).count():
                wrong.append(f"{path} tab {tab.inner_text()}")
        admin_page.unroute_all(behavior="ignoreErrors")

    for path in [f"/app/{key}" for key in pages] + ["/app/", "/app/konto", "/app/hilfe"]:
        visit(path, "**/ui-api/**")
    # Sections that load on their own inside a page that itself loaded fine.
    visit("/app/system/verbindungen", "**/ui-api/matter**")
    visit("/app/hilfe", "**/ui-api/glossary**")
    assert wrong == [], "\n".join(wrong)
