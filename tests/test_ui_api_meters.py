"""The page "meters" under `/ui-api/meters` (card D9336213, concept section 4).

The rules live in `services/meter_management.py` and are tested with REST and MCP; tested
here is what the web adapter adds: the page document, decimal commas, the replacement
day, the people-facing errors, and that `meter.manage` alone never yields a value. All
numbers and values are invented.
"""

from collections.abc import Callable
from datetime import timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.helpers import user_with_permissions
from tests.meter_fixtures import (
    BATH_NUMBER,
    FOUND_NUMBER,
    D,
    House,
    flowing,
    found,
    house,
    point_meter,
)
from thermoctl.auth.csrf import CSRF_HEADER, csrf_token
from thermoctl.config import get_settings
from thermoctl.db.base import utcnow
from thermoctl.db.models.metering import Meter, MeterPoint
from thermoctl.domain.credentials.sessions import COOKIE_NAME
from thermoctl.services import metering

Als = Callable[[list[tuple[str, int | None]]], TestClient]
URL = "/ui-api/meters"
MANAGE, READ = ("meter.manage", None), ("meter.read", None)


@pytest.fixture
def home(session: Session) -> House:
    return house(session)


@pytest.fixture
def inbox(client: TestClient) -> metering.MeterInbox:
    return client.app.state.meter_inbox  # type: ignore[attr-defined]


def send(client: TestClient, method: str, url: str, body: Any = None) -> Any:
    cookie = client.cookies.get(COOKIE_NAME)
    assert cookie is not None
    token = csrf_token(cookie, get_settings().secret_key.get_secret_value())
    return client.request(method, url, json=body, headers={CSRF_HEADER: token})


def ok(response: Any) -> dict[str, Any]:
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


def point(page: dict[str, Any], point_id: int) -> dict[str, Any]:
    return next(p for p in page["points"] if p["id"] == point_id)


def writes(home: House, discovered: str) -> list[tuple[str, str, Any]]:
    target = f"{URL}/points/{home.bath_point.id}"
    return [
        ("POST", f"{URL}/adopt", {"discovered_id": discovered, "name": "New"}),
        ("POST", f"{URL}/discovered/{discovered}/dismiss", None),
        ("PUT", target, {"name": "Renamed", "zone_id": None}),
        ("POST", f"{target}/replace", {"discovered_id": discovered, "end_value": "101"}),
        ("POST", f"{target}/remove", {"keep_values": True}),
        ("PUT", f"{URL}/settings", SETTINGS),
    ]


SETTINGS = {
    "flow_alert_enabled": False, "flow_alert_hours": 12, "cutoff_month": 6, "cutoff_day": 30,
    "reading_retention_days": 60, "day_retention_days": 730,
}


def test_needs_a_session_and_meter_manage(
    client: TestClient, client_als: Als, home: House, inbox: metering.MeterInbox
) -> None:
    assert client.get(URL).status_code == 401
    web = client_als([READ, ("device.manage", None)])
    assert web.get(URL).status_code == 403
    discovered = found(inbox)
    for method, url, body in writes(home, discovered):
        response = send(web, method, url, body)
        assert response.status_code == 403, (method, url, response.text)
        assert "meter." not in response.json()["detail"]
    assert [e.id for e in inbox.entries()] == [discovered]


def test_writes_need_the_csrf_header(
    client_als: Als, home: House, inbox: metering.MeterInbox
) -> None:
    web = client_als([MANAGE])
    for method, url, body in writes(home, found(inbox)):
        assert web.request(method, url, json=body).status_code == 403, (method, url)


def test_page_without_read_right_shows_no_value(
    client_als: Als, home: House, session: Session, inbox: metering.MeterInbox
) -> None:
    flowing(session, home.bath_point)
    found(inbox)
    page = ok(client_als([MANAGE]).get(URL))

    bath = point(page, home.bath_point.id)
    assert bath["meter_number"] == BATH_NUMBER and bath["zone_name"] == home.bath.display_name
    assert bath["reading"] is None and bath["flow_alert"] is None
    assert bath["values_visible"] is False
    assert page["discovered"][0]["meter_number"] == FOUND_NUMBER
    assert "42" not in str(page["discovered"][0].get("value", ""))
    assert {z["id"] for z in page["zones"]} == {home.bath.id, home.kitchen.id}
    assert page["readers"] == []


def test_page_with_read_right_shows_value_alert_and_readers(
    client_als: Als, home: House, session: Session, inbox: metering.MeterInbox
) -> None:
    flowing(session, home.bath_point)
    user_with_permissions(session, "resident", [("meter.read", home.bath.id)])
    page = ok(client_als([MANAGE, READ]).get(URL))

    bath = point(page, home.bath_point.id)
    assert bath["reading"] == str(point_meter(session, home.bath_point).last_value)
    assert bath["flow_alert"] is True and bath["values_visible"] is True
    assert "gruppe-resident" in page["readers"]
    assert page["settings"]["flow_alert_hours"] == 6


def test_receiver_state(client_als: Als, home: House, inbox: metering.MeterInbox) -> None:
    web = client_als([MANAGE])
    assert ok(web.get(URL))["receiver"] == {"state": "never", "since": None}
    inbox.set_receiver("mqtt", True, utcnow())
    assert ok(web.get(URL))["receiver"]["state"] == "connected"
    inbox.set_receiver("mqtt", False, utcnow())
    gone = ok(web.get(URL))["receiver"]
    assert gone["state"] == "offline" and gone["since"]


def test_adopt_with_decimal_comma_and_room(
    client_als: Als, home: House, session: Session, inbox: metering.MeterInbox
) -> None:
    web = client_als([MANAGE, READ])
    discovered = found(inbox)
    page = ok(send(web, "POST", f"{URL}/adopt", {
        "discovered_id": discovered, "name": "Warmwasser", "zone_id": home.kitchen.id,
        "start_value": "41,5",
    }))

    new = next(p for p in page["points"] if p["name"] == "Warmwasser")
    assert new["reading"] == "41.500" and new["zone_id"] == home.kitchen.id
    assert page["discovered"] == []


def test_dismiss_hides_the_meter(
    client_als: Als, home: House, inbox: metering.MeterInbox
) -> None:
    web = client_als([MANAGE])
    discovered = found(inbox)
    url = f"{URL}/discovered/{discovered}/dismiss"
    assert ok(send(web, "POST", url))["discovered"] == []
    gone = send(web, "POST", url)
    assert gone.status_code == 404 and gone.json()["code"] == "not_found"


def test_rename_and_move(client_als: Als, home: House) -> None:
    web = client_als([MANAGE])
    page = ok(send(web, "PUT", f"{URL}/points/{home.flat_point.id}", {
        "name": "Kaltwasser Küche", "zone_id": home.kitchen.id,
    }))
    moved = point(page, home.flat_point.id)
    assert moved["name"] == "Kaltwasser Küche" and moved["zone_id"] == home.kitchen.id


def test_move_that_would_reveal_history_is_explained_in_words(
    client_als: Als, home: House
) -> None:
    web = client_als([MANAGE, ("meter.read", home.kitchen.id)])
    response = send(web, "PUT", f"{URL}/points/{home.bath_point.id}", {
        "name": "x", "zone_id": home.kitchen.id,
    })
    assert response.status_code == 403
    detail = response.json()["detail"]
    assert "Verbrauch" in detail and "meter." not in detail


@pytest.mark.parametrize("day", [None, "today"])
def test_replace(
    client_als: Als, home: House, session: Session, inbox: metering.MeterInbox, day: str | None
) -> None:
    web = client_als([MANAGE, READ])
    discovered = found(inbox, value="0.250")
    if day == "today":
        day = ok(web.get(URL))["today"]
    page = ok(send(web, "POST", f"{URL}/points/{home.bath_point.id}/replace", {
        "discovered_id": discovered, "end_value": "101,25", "start_value": "0", "day": day,
    }))

    assert point(page, home.bath_point.id)["meter_number"] == FOUND_NUMBER
    session.expire_all()
    old = session.scalars(select(Meter).where(Meter.external_id == BATH_NUMBER)).one()
    assert old.end_value == D("101.25")


@pytest.mark.parametrize(
    ("body", "status"),
    [
        ({"end_value": "viel"}, 422),
        ({"end_value": "101", "day": "gestern"}, 422),
        ({"end_value": "101", "day": "2999-01-01"}, 422),
        ({"end_value": "1"}, 422),
    ],
)
def test_replace_refuses(
    client_als: Als, home: House, inbox: metering.MeterInbox,
    body: dict[str, str], status: int,
) -> None:
    web = client_als([MANAGE, READ])
    response = send(
        web, "POST", f"{URL}/points/{home.bath_point.id}/replace",
        {"discovered_id": found(inbox), **body},
    )
    assert response.status_code == status, response.text
    assert response.json()["detail"]


@pytest.mark.parametrize("keep", [True, False])
def test_remove(client_als: Als, home: House, session: Session, keep: bool) -> None:
    web = client_als([MANAGE])
    page = ok(send(web, "POST", f"{URL}/points/{home.bath_point.id}/remove", {
        "keep_values": keep,
    }))
    ids = [p["id"] for p in page["points"]]
    assert (home.bath_point.id in ids) is keep
    if keep:
        assert point(page, home.bath_point.id)["removed"] is True
    session.expire_all()
    assert (session.get(MeterPoint, home.bath_point.id) is not None) is keep


def test_settings(client_als: Als, home: House) -> None:
    web = client_als([MANAGE])
    page = ok(send(web, "PUT", f"{URL}/settings", SETTINGS))
    assert page["settings"] == SETTINGS
    refused = send(web, "PUT", f"{URL}/settings", {**SETTINGS, "cutoff_month": 2, "cutoff_day": 31})
    assert refused.status_code == 422
    assert ok(web.get(URL))["settings"] == SETTINGS


def test_navigation_offers_the_page_only_to_administrators(
    client_als: Als, home: House
) -> None:
    def paths(web: TestClient) -> list[str]:
        return [item["path"] for item in ok(web.get("/ui-api/bootstrap"))["navigation"]]

    assert "/meters" in paths(client_als([MANAGE]))
    assert "/meters" not in paths(client_als([READ]))


def test_a_dialog_opened_on_another_meter_changes_nothing(
    client_als: Als, home: House, session: Session, inbox: metering.MeterInbox
) -> None:
    """Someone else replaced the meter while the dialog was open."""
    web = client_als([MANAGE, READ])
    target = f"{URL}/points/{home.bath_point.id}"
    ok(send(web, "POST", f"{target}/replace", {
        "discovered_id": found(inbox, value="0"), "end_value": "101", "meter_number": BATH_NUMBER,
    }))
    stale = [
        ("POST", f"{target}/remove", {"keep_values": False, "meter_number": BATH_NUMBER}),
        ("POST", f"{target}/replace", {
            "discovered_id": found(inbox, number="FFFF0002"), "end_value": "102",
            "meter_number": BATH_NUMBER,
        }),
    ]
    for method, url, body in stale:
        response = send(web, method, url, body)
        assert response.status_code == 409, response.text
        assert "inzwischen" in response.json()["detail"]
    assert point_meter(session, home.bath_point).external_id == FOUND_NUMBER


def test_rename_and_room_change_only_what_they_name(client_als: Als, home: House) -> None:
    web = client_als([MANAGE])
    target = f"{URL}/points/{home.bath_point.id}"
    renamed = point(ok(send(web, "PUT", target, {"name": "Bad neu"})), home.bath_point.id)
    assert renamed["zone_id"] == home.bath.id and renamed["name"] == "Bad neu"
    moved = point(ok(send(web, "PUT", target, {"zone_id": None})), home.bath_point.id)
    assert moved["zone_id"] is None and moved["name"] == "Bad neu"


def test_replacement_on_an_earlier_day_after_that_days_last_value(
    client_als: Als, home: House, session: Session, inbox: metering.MeterInbox
) -> None:
    """The old meter reported in the afternoon; a day has no time of day to compare with."""
    meter = point_meter(session, home.bath_point)
    yesterday = (utcnow() - timedelta(days=1)).replace(hour=15, minute=0)
    meter.last_at = yesterday
    session.flush()
    web = client_als([MANAGE, READ])
    ok(send(web, "POST", f"{URL}/points/{home.bath_point.id}/replace", {
        "discovered_id": found(inbox, value="0"), "end_value": "101",
        "day": yesterday.date().isoformat(),
    }))


def test_changing_an_unknown_meter_is_not_found(client_als: Als, home: House) -> None:
    response = send(client_als([MANAGE]), "PUT", f"{URL}/points/999999", {"name": "Keller"})
    assert response.status_code == 404
    assert response.json()["code"] == "not_found"


def test_replacement_without_the_last_reading_changes_nothing(
    client_als: Als, home: House, session: Session, inbox: metering.MeterInbox
) -> None:
    response = send(
        client_als([MANAGE]), "POST", f"{URL}/points/{home.bath_point.id}/replace",
        {"discovered_id": found(inbox), "end_value": " "},
    )
    assert response.status_code == 422
    assert response.json()["detail"] == "Bitte den letzten Stand angeben."
    session.expire_all()
    assert point_meter(session, home.bath_point).external_id == BATH_NUMBER
