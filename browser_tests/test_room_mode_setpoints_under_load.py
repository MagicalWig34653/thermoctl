"""Raumseite, „Temperaturen je Modus“: Speichern, während im Hintergrund geschrieben wird.

Karte 9C24BDA9. Nachts unter Last antwortete `PUT .../modes/{id}/setpoint` sporadisch mit 500:
SQLite meldet beim Schreiben „database is locked“, wenn eine andere Verbindung (die
Regelschleife) zwischen dem Lesen und dem Schreiben der Anfrage festgeschrieben hat.

Hier schreibt ein Thread laufend in die Datenbank des Live-Servers, während der Browser den
Block „Tag und Nacht ändern, speichern“ zwanzigmal durchläuft -- wie in der Nacht, nur
absichtlich. Jede Runde muss beide Werte speichern, kein Teilfehler, keine rohe Fehlermeldung.
"""

from __future__ import annotations

import threading
import uuid
from collections.abc import Iterator

import pytest
from playwright.sync_api import Page, expect
from sqlalchemy import text

from browser_tests.conftest import LiveServer
from browser_tests.live_server import _live_server
from browser_tests.seed import create_schedule_zone

pytestmark = pytest.mark.browser

ROUNDS = 20


@pytest.fixture(scope="module")
def live_server() -> Iterator[LiveServer]:
    yield from _live_server("")


@pytest.fixture
def room_id(live_server: LiveServer) -> int:
    with live_server.session() as session:
        zone = create_schedule_zone(session, f"Modusraum {uuid.uuid4().hex[:6]}")
        session.commit()
        return int(zone.id)


@pytest.fixture
def background_writes(live_server: LiveServer) -> Iterator[list[int]]:
    """Schreibt im Takt von Millisekunden in die Datenbank, bis der Test fertig ist.

    Eine eigene Zone, die die Raumseite nicht zeigt; jede Änderung ist ein echter Commit,
    der den Lesestand einer gleichzeitig laufenden Anfrage veraltet macht."""
    with live_server.session() as session:
        other = create_schedule_zone(session, f"Hintergrund {uuid.uuid4().hex[:6]}")
        session.commit()
        other_id = int(other.id)
    stop = threading.Event()
    commits: list[int] = [0]

    def write() -> None:
        while not stop.is_set():
            with live_server.session() as session:
                session.execute(
                    text("UPDATE zone SET display_name = :name WHERE id = :id"),
                    {"name": f"Hintergrund {commits[0] % 2}", "id": other_id},
                )
                session.commit()
            commits[0] += 1

    thread = threading.Thread(target=write, daemon=True)
    thread.start()
    yield commits
    stop.set()
    thread.join(timeout=10)


def test_block_saves_every_round_while_the_database_is_written_to(
    admin_page: Page, room_id: int, background_writes: list[int]
) -> None:
    admin_page.set_viewport_size({"width": 1280, "height": 900})
    admin_page.goto(f"/app/raeume/{room_id}")
    expect(admin_page.get_by_role("heading", level=1)).to_contain_text("Modusraum")
    card = admin_page.locator("summary", has_text="Temperaturen je Modus").locator("xpath=..")
    tag = card.get_by_label("Tag", exact=False).first
    nacht = card.get_by_label("Nacht", exact=False).first
    save = card.get_by_role("button", name="Speichern")

    statuses: list[int] = []
    admin_page.on(
        "response",
        lambda response: statuses.append(response.status)
        if response.request.method == "PUT" and response.url.endswith("/setpoint")
        else None,
    )
    for round_no in range(ROUNDS):
        day = 20 + (round_no % 2)  # wechselt, damit jede Runde wirklich etwas ändert
        tag.fill(f"{day},5")
        nacht.fill(f"{day - 4},5")
        save.click()
        # Erst wenn beide Antworten da sind, ist die Runde zu Ende (die Meldung der Vorrunde
        # könnte noch stehen).
        deadline = 100
        while len(statuses) < 2 * (round_no + 1) and deadline:
            admin_page.wait_for_timeout(100)
            deadline -= 1
        assert statuses[2 * round_no :] == [200, 200], (round_no, statuses)
        expect(card.get_by_text("2 Temperaturen gespeichert.")).to_be_visible()
        expect(admin_page.get_by_text("Fehler 500", exact=False)).to_have_count(0)
        expect(admin_page.get_by_text("Internal Server Error")).to_have_count(0)
        expect(save).to_be_disabled()
    assert statuses == [200] * (2 * ROUNDS)
    assert background_writes[0] > 0
