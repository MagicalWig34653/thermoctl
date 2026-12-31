"""REST endpoints of the water meters (card 0E1BC613, concept section 5).

Every endpoint once with its right and once without; `meter.manage` alone never yields
consumption, `meter.read` is per room.
"""

import logging
from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from tests.meter_fixtures import (
    BATH_NUMBER,
    FLAT_NUMBER,
    FOUND_NUMBER,
    D,
    House,
    flowing,
    found,
    house,
    point_meter,
    token,
)
from thermoctl.db.base import utcnow
from thermoctl.db.models.metering import Meter, MeterDay, MeterPoint
from thermoctl.db.models.operations import AuditEvent
from thermoctl.services import meter_management, metering

API = "/api/v1"
READ, MANAGE = ("meter.read", None), ("meter.manage", None)
VALUE_FIELDS = ("reading", "continuous_flow", "flow_alert")

Headers = Callable[..., dict[str, str]]


@pytest.fixture
def home(session: Session) -> House:
    return house(session)


@pytest.fixture
def as_(session: Session, home: House) -> Headers:
    count = 0

    def _as(*permissions: tuple[str, int | None]) -> dict[str, str]:
        nonlocal count
        count += 1
        return {"Authorization": f"Bearer {token(session, f'u{count}', *permissions)}"}

    return _as


@pytest.fixture
def inbox(client: TestClient) -> metering.MeterInbox:
    return client.app.state.meter_inbox  # type: ignore[attr-defined]


def calls(home: House, discovered: str = "nothing") -> list[tuple[str, str, Any]]:
    point = f"{API}/meter-points/{home.bath_point.id}"
    return [
        ("GET", f"{API}/meter-points", None),
        ("GET", point, None),
        ("GET", f"{point}/consumption", None),
        ("POST", f"{point}/acknowledge-flow", {"answer": "all_ok"}),
        ("GET", f"{API}/meters/discovered", None),
        ("POST", f"{API}/meters/discovered/{discovered}/dismiss", None),
        ("POST", f"{API}/meter-points", {"discovered_id": discovered, "name": "New"}),
        ("PUT", point, {"name": "Renamed", "zone_id": home.bath.id}),
        ("POST", f"{point}/replace", {"discovered_id": discovered, "end_value": "101"}),
        ("DELETE", f"{point}?keep_values=true", None),
        ("GET", f"{API}/meter-settings", None),
        ("PUT", f"{API}/meter-settings", SETTINGS),
    ]


SETTINGS = {
    "flow_alert_enabled": False, "flow_alert_hours": 12, "cutoff_month": 6, "cutoff_day": 30,
    "reading_retention_days": 60, "day_retention_days": 400,
}


def test_no_endpoint_works_without_a_token(client: TestClient, home: House) -> None:
    for method, url, body in calls(home):
        assert client.request(method, url, json=body).status_code == 401, (method, url)


def test_no_endpoint_works_without_a_meter_right(
    client: TestClient, home: House, as_: Headers, session: Session
) -> None:
    headers = as_(("zone.read", None), ("device.manage", None), ("setting.manage", None))
    for method, url, body in calls(home):
        response = client.request(method, url, json=body, headers=headers)
        assert response.status_code == 403, (method, url, response.text)
    assert session.get_one(MeterPoint, home.bath_point.id).name == "Cold water bath"


def test_meter_read_alone_manages_nothing(
    client: TestClient, home: House, as_: Headers, inbox: metering.MeterInbox
) -> None:
    headers = as_(READ)
    for method, url, body in calls(home, found(inbox))[4:]:
        response = client.request(method, url, json=body, headers=headers)
        assert response.status_code == 403, (method, url, response.text)
        assert "meter.manage" in response.json()["detail"]
    assert len(inbox.entries()) == 1


def test_a_reader_sees_points_and_values(client: TestClient, home: House, as_: Headers) -> None:
    body = client.get(f"{API}/meter-points", headers=as_(READ)).json()
    assert [p["name"] for p in body] == ["Cold water bath", "Cold water flat"]
    bath = body[0]
    assert bath["meter_number"] == BATH_NUMBER
    assert (bath["zone_id"], bath["zone_name"], bath["unit"]) == (home.bath.id, "Bath", "m3")
    assert bath["consumption_visible"] is True and bath["reading"] == "100.000"
    one = client.get(f"{API}/meter-points/{home.bath_point.id}", headers=as_(READ)).json()
    assert one == bath


def test_the_right_is_per_room(client: TestClient, home: House, as_: Headers) -> None:
    headers = as_(("meter.read", home.bath.id))
    body = client.get(f"{API}/meter-points", headers=headers).json()
    assert [p["id"] for p in body] == [home.bath_point.id]
    # A meter without a room needs the plant-wide right; unknown and foreign look alike.
    for url in (f"{home.flat_point.id}", f"{home.flat_point.id}/consumption", "999999"):
        assert client.get(f"{API}/meter-points/{url}", headers=headers).status_code == 404
    other = as_(("meter.read", home.kitchen.id))
    assert client.get(f"{API}/meter-points", headers=other).json() == []
    assert client.get(
        f"{API}/meter-points/{home.bath_point.id}/consumption", headers=other
    ).status_code == 404


def test_meter_manage_alone_yields_no_consumption(
    client: TestClient, home: House, as_: Headers, session: Session
) -> None:
    flowing(session, home.bath_point)
    headers = as_(MANAGE)
    response = client.get(f"{API}/meter-points", headers=headers)
    assert response.status_code == 200
    bath = response.json()[0]
    assert bath["meter_number"] == BATH_NUMBER and bath["zone_name"] == "Bath"
    assert bath["reception"] in ("good", "weak", "none")
    assert bath["consumption_visible"] is False
    assert [bath[field] for field in VALUE_FIELDS] == [None, None, None]
    assert "100.0" not in response.text
    point = f"{API}/meter-points/{home.bath_point.id}"
    consumption = client.get(f"{point}/consumption", headers=headers)
    assert consumption.status_code == 403 and "meter.read" in consumption.json()["detail"]
    assert client.post(
        f"{point}/acknowledge-flow", json={"answer": "all_ok"}, headers=headers
    ).status_code == 403


def test_manage_with_read_for_one_room_shows_values_only_there(
    client: TestClient, home: House, as_: Headers
) -> None:
    body = client.get(
        f"{API}/meter-points", headers=as_(MANAGE, ("meter.read", home.bath.id))
    ).json()
    assert [(p["consumption_visible"], p["reading"]) for p in body] == [
        (True, "100.000"), (False, None),
    ]


def test_consumption_of_a_month_and_a_year(client: TestClient, home: House, as_: Headers) -> None:
    url = f"{API}/meter-points/{home.bath_point.id}/consumption"
    month = client.get(url, params={"period": "month", "date": "2026-06-15"},
                       headers=as_(READ)).json()
    assert (month["start"], month["end"]) == ("2026-06-01", "2026-06-30")
    assert (month["total"], month["estimated"], month["unit"]) == ("0.200", True, "m3")
    assert len(month["buckets"]) == 30
    assert month["buckets"][1] == {"start": "2026-06-02", "consumption": "0.200",
                                   "estimated": True}
    assert month["buckets"][0]["consumption"] is None
    year = client.get(url, params={"period": "year", "date": "2026-01-01"},
                      headers=as_(READ)).json()
    assert year["total"] == "0.300" and len(year["buckets"]) == 12
    assert year["buckets"][4]["consumption"] == "0.100"


def test_consumption_of_a_day_has_hours(
    client: TestClient, home: House, as_: Headers, session: Session
) -> None:
    for minutes, value in ((10, "100.020"), (70, "100.050")):
        metering.record_reading(session, metering.MeterReading(
            source="mqtt", external_id=BATH_NUMBER, kind="cold_water", unit="m3", value=D(value),
            received_at=datetime(2026, 5, 30, 8) + timedelta(minutes=minutes),
        ))
    body = client.get(
        f"{API}/meter-points/{home.bath_point.id}/consumption",
        params={"period": "day", "date": "2026-05-30"}, headers=as_(READ),
    ).json()
    hours = {b["start"]: b["consumption"] for b in body["buckets"]}
    assert len(hours) == 24
    # 08:00 UTC: measured from the start value; 09:00 UTC: from the hour before.
    assert hours["2026-05-30T08:00:00Z"] == "0.020"
    assert hours["2026-05-30T09:00:00Z"] == "0.030"
    assert hours["2026-05-30T12:00:00Z"] is None
    assert body["total"] == "0.150"


def test_a_day_without_values_is_not_zero(client: TestClient, home: House, as_: Headers) -> None:
    body = client.get(
        f"{API}/meter-points/{home.bath_point.id}/consumption", headers=as_(READ)
    ).json()
    assert body["period"] == "day" and body["total"] is None
    assert body["last_received_at"] is None


@pytest.mark.parametrize("params", [{"period": "week"}, {"date": "today"}])
def test_consumption_rejects_unknown_periods(
    client: TestClient, home: House, as_: Headers, params: dict[str, str]
) -> None:
    url = f"{API}/meter-points/{home.bath_point.id}/consumption"
    assert client.get(url, params=params, headers=as_(READ)).status_code == 422


@pytest.mark.parametrize("answer", ["all_ok", "remind_tomorrow"])
def test_continuous_flow_can_be_acknowledged(
    client: TestClient, home: House, as_: Headers, session: Session, answer: str
) -> None:
    flowing(session, home.bath_point)
    headers = as_(("meter.read", home.bath.id))
    point = f"{API}/meter-points/{home.bath_point.id}"
    before = client.get(point, headers=headers).json()
    assert (before["continuous_flow"], before["flow_alert"]) == (True, True)
    response = client.post(f"{point}/acknowledge-flow", json={"answer": answer}, headers=headers)
    assert response.status_code == 200, response.text
    assert (response.json()["continuous_flow"], response.json()["flow_alert"]) == (True, False)
    assert client.get(point, headers=headers).json()["flow_alert"] is False


def test_nothing_to_acknowledge_without_continuous_flow(
    client: TestClient, home: House, as_: Headers
) -> None:
    url = f"{API}/meter-points/{home.bath_point.id}/acknowledge-flow"
    assert client.post(url, json={"answer": "all_ok"}, headers=as_(READ)).status_code == 422
    assert client.post(url, json={"answer": "never"}, headers=as_(READ)).status_code == 422


def test_discovered_meters_show_number_and_reception_but_no_values(
    client: TestClient, as_: Headers, inbox: metering.MeterInbox
) -> None:
    discovered = found(inbox, value="4711.125")
    response = client.get(f"{API}/meters/discovered", headers=as_(MANAGE, READ))
    assert "4711" not in response.text
    [entry] = response.json()
    assert (entry["id"], entry["meter_number"], entry["kind"], entry["reception"]) == (
        discovered, FOUND_NUMBER, "cold_water", "good",
    )
    assert FOUND_NUMBER not in discovered


def test_a_dismissed_meter_stays_away_until_restart(
    client: TestClient, as_: Headers, inbox: metering.MeterInbox
) -> None:
    discovered = found(inbox)
    headers = as_(MANAGE)
    url = f"{API}/meters/discovered/{discovered}/dismiss"
    assert client.post(url, headers=headers).status_code == 204
    inbox.note(metering.MeterReading(
        source="mqtt", external_id=FOUND_NUMBER, kind="cold_water", unit="m3", value=D("43"),
        received_at=utcnow(),
    ))
    assert client.get(f"{API}/meters/discovered", headers=headers).json() == []
    assert client.post(url, headers=headers).status_code == 404


def test_adopting_takes_the_reported_value_without_showing_it(
    client: TestClient, home: House, as_: Headers, inbox: metering.MeterInbox, session: Session
) -> None:
    response = client.post(f"{API}/meter-points", headers=as_(MANAGE), json={
        "discovered_id": found(inbox, value="4711.125"), "name": "Warm water",
        "zone_id": home.kitchen.id,
    })
    assert response.status_code == 201, response.text
    assert "4711" not in response.text
    point_id = response.json()["id"]
    meter = session.scalars(select(Meter).where(Meter.meter_point_id == point_id)).one()
    assert (meter.external_id, meter.start_value) == (FOUND_NUMBER, D("4711.125"))
    assert inbox.entries() == ()


@pytest.mark.parametrize("change", [
    {"discovered_id": "unknown"}, {"name": " "}, {"zone_id": 999999}, {"start_value": "-1"},
    {"start_value": "NaN"}, {"start_value": "1e12"},
])
def test_adopting_refuses_bad_input(
    client: TestClient, home: House, as_: Headers, inbox: metering.MeterInbox,
    session: Session, change: dict[str, object],
) -> None:
    body = {"discovered_id": found(inbox), "name": "Warm water", **change}
    response = client.post(f"{API}/meter-points", headers=as_(MANAGE), json=body)
    assert response.status_code in (404, 422), response.text
    assert len(list(session.scalars(select(MeterPoint)))) == 2


def test_renaming_and_moving(client: TestClient, home: House, as_: Headers) -> None:
    url = f"{API}/meter-points/{home.bath_point.id}"
    body = client.put(url, headers=as_(MANAGE), json={"name": "Shower", "zone_id": None}).json()
    assert (body["name"], body["zone_id"], body["reading"]) == ("Shower", None, None)


def test_moving_a_meter_never_grants_its_consumption(
    client: TestClient, home: House, as_: Headers, session: Session
) -> None:
    headers = as_(MANAGE, ("meter.read", home.kitchen.id))
    response = client.put(
        f"{API}/meter-points/{home.bath_point.id}", headers=headers,
        json={"name": "Mine now", "zone_id": home.kitchen.id},
    )
    assert response.status_code == 403, response.text
    assert session.get_one(MeterPoint, home.bath_point.id).zone_id == home.bath.id


def test_replacing_books_the_old_meter(
    client: TestClient, home: House, as_: Headers, inbox: metering.MeterInbox, session: Session
) -> None:
    old = point_meter(session, home.bath_point)
    at = old.last_at + timedelta(days=1)
    response = client.post(
        f"{API}/meter-points/{home.bath_point.id}/replace", headers=as_(MANAGE),
        json={"discovered_id": found(inbox), "end_value": "100.500", "start_value": "0",
              "at": at.isoformat() + "Z"},
    )
    assert response.status_code == 200, response.text
    assert response.json()["meter_number"] == FOUND_NUMBER
    assert response.json()["reading"] is None
    assert point_meter(session, home.bath_point).start_value == 0
    assert old.end_value == D("100.500") and old.removed_at == at


@pytest.mark.parametrize("change", [
    {"end_value": "99"}, {"at": "2020-01-01T00:00:00Z"}, {"at": "2099-01-01T00:00:00Z"},
    {"at": "0001-01-01T00:00:00+01:00"},  # no UTC equivalent
])
def test_replacing_refuses_bad_input(
    client: TestClient, home: House, as_: Headers, inbox: metering.MeterInbox,
    session: Session, change: dict[str, str],
) -> None:
    body = {"discovered_id": found(inbox), "end_value": "101", **change}
    response = client.post(
        f"{API}/meter-points/{home.bath_point.id}/replace", headers=as_(MANAGE, READ), json=body
    )
    assert response.status_code == 422, response.text
    assert point_meter(session, home.bath_point).external_id == BATH_NUMBER


@pytest.mark.parametrize("keep", [True, False])
def test_removing_keeps_or_deletes_the_values(
    client: TestClient, home: House, as_: Headers, session: Session, keep: bool
) -> None:
    point_id = home.bath_point.id
    headers = as_(MANAGE, READ)
    url = f"{API}/meter-points/{point_id}"
    assert client.delete(url, headers=headers).status_code == 422  # the choice is required
    assert client.delete(f"{url}?keep_values={keep}", headers=headers).status_code == 204
    session.expire_all()
    if keep:
        body = client.get(url, headers=headers).json()
        assert body["removed"] is True and body["meter_number"] is None
        assert session.scalars(select(MeterDay).where(MeterDay.meter_point_id == point_id)).all()
    else:
        assert client.get(url, headers=headers).status_code == 404
        assert not session.scalars(
            select(MeterDay).where(MeterDay.meter_point_id == point_id)
        ).all()


def test_settings_are_read_and_written(
    client: TestClient, home: House, as_: Headers, session: Session
) -> None:
    headers = as_(MANAGE)
    url = f"{API}/meter-settings"
    assert client.get(url, headers=headers).json() == {
        "flow_alert_enabled": True, "flow_alert_hours": 6, "cutoff_month": 12, "cutoff_day": 31,
        "reading_retention_days": 30, "day_retention_days": 1095,
    }
    assert client.put(url, headers=headers, json=SETTINGS).json() == SETTINGS
    assert client.get(url, headers=headers).json() == SETTINGS
    session.expire_all()
    point = session.get_one(MeterPoint, home.flat_point.id)
    assert (point.cutoff_month, point.cutoff_day) == (6, 30)


@pytest.mark.parametrize("change", [
    {"flow_alert_hours": 0}, {"flow_alert_hours": 49}, {"cutoff_month": 2, "cutoff_day": 30},
    {"reading_retention_days": 2}, {"day_retention_days": 30},
])
def test_settings_outside_their_range_are_refused(
    client: TestClient, home: House, as_: Headers, change: dict[str, int]
) -> None:
    response = client.put(
        f"{API}/meter-settings", headers=as_(MANAGE), json={**SETTINGS, **change}
    )
    assert response.status_code == 422, response.text


def test_the_audit_names_no_values_and_no_numbers(
    client: TestClient, home: House, as_: Headers, inbox: metering.MeterInbox,
    session: Session, caplog: pytest.LogCaptureFixture,
) -> None:
    headers = as_(MANAGE)
    with caplog.at_level(logging.DEBUG, logger="thermoctl"):
        for method, url, body in calls(home, found(inbox, value="4711.125"))[6:]:
            client.request(method, url, json=body, headers=headers)
    events = session.scalars(
        select(AuditEvent).where(AuditEvent.action.like("meter.%"))
    ).all()
    assert {e.action for e in events} >= {"meter.adopt", "meter.update", "meter.remove",
                                         "meter.settings"}
    text = " ".join(f"{e.summary} {e.detail} {e.object_id}" for e in events) + caplog.text
    for secret in (FOUND_NUMBER, BATH_NUMBER, FLAT_NUMBER, "4711"):
        assert secret not in text


@pytest.mark.parametrize("end_value", ["0", "99.999", "100", "100.001"])
def test_replacing_without_meter_read_never_tells_the_old_value(
    client: TestClient, home: House, as_: Headers, inbox: metering.MeterInbox,
    session: Session, end_value: str,
) -> None:
    """Accepting or refusing by the stored value would let a manager search for it."""
    old = point_meter(session, home.bath_point)
    response = client.post(
        f"{API}/meter-points/{home.bath_point.id}/replace", headers=as_(MANAGE),
        json={"discovered_id": found(inbox), "end_value": end_value,
              "at": (old.last_at + timedelta(days=1)).isoformat()},
    )
    assert response.status_code == 200, response.text
    session.refresh(old)
    assert old.end_value == max(D(end_value), D("100"))


@pytest.mark.parametrize("field", ["end_value", "start_value"])
def test_values_that_round_out_of_the_column_are_refused(
    client: TestClient, home: House, as_: Headers, inbox: metering.MeterInbox, field: str
) -> None:
    body = {"discovered_id": found(inbox), "end_value": "101", field: "99999999999.9999"}
    response = client.post(
        f"{API}/meter-points/{home.bath_point.id}/replace", headers=as_(MANAGE), json=body
    )
    assert response.status_code == 422, response.text


@pytest.mark.parametrize("field", ["cutoff_month", "cutoff_day", "flow_alert_hours"])
def test_huge_numbers_are_refused(
    client: TestClient, home: House, as_: Headers, field: str
) -> None:
    response = client.put(
        f"{API}/meter-settings", headers=as_(MANAGE), json={**SETTINGS, field: 10**20}
    )
    assert response.status_code == 422, response.text


def test_huge_ids_are_unknown(
    client: TestClient, home: House, as_: Headers, inbox: metering.MeterInbox
) -> None:
    headers = as_(MANAGE, READ)
    assert client.get(f"{API}/meter-points/{2**70}", headers=headers).status_code == 404
    response = client.post(
        f"{API}/meter-points", headers=headers,
        json={"discovered_id": found(inbox), "name": "x", "zone_id": 2**70},
    )
    assert response.status_code == 422, response.text


def test_a_meter_that_still_sends_counts_as_received(
    client: TestClient, home: House, as_: Headers, inbox: metering.MeterInbox,
    session: Session,
) -> None:
    """A value below the last accepted one is not booked, but it did arrive."""
    metering.take_in(session, inbox, metering.MeterReading(
        source="mqtt", external_id=BATH_NUMBER, kind="cold_water", unit="m3", value=D("1"),
        received_at=utcnow(), signal=-95,
    ))
    body = client.get(f"{API}/meter-points/{home.bath_point.id}", headers=as_(MANAGE)).json()
    assert (body["reception"], body["counter_went_down"]) == ("weak", True)
    assert body["last_received_at"] is not None


def test_a_restarted_service_forgets_what_it_saw(inbox: metering.MeterInbox) -> None:
    discovered = found(inbox)
    inbox.set_receiver("mqtt", False, utcnow())
    assert inbox.dismiss(discovered)
    inbox.clear()
    assert inbox.receiver("mqtt") is None
    assert found(inbox) != discovered


def test_a_receiver_offline_for_an_hour_means_no_reception(
    client: TestClient, home: House, as_: Headers, inbox: metering.MeterInbox,
    session: Session,
) -> None:
    flowing(session, home.bath_point)
    headers = as_(MANAGE)
    url = f"{API}/meter-points/{home.bath_point.id}"
    found(inbox)
    inbox.set_receiver("mqtt", False, utcnow() - timedelta(minutes=30))
    assert client.get(url, headers=headers).json()["reception"] == "good"
    inbox.set_receiver("mqtt", True, utcnow())
    inbox.set_receiver("mqtt", False, utcnow() - timedelta(hours=2))
    assert client.get(url, headers=headers).json()["reception"] == "none"
    [entry] = client.get(f"{API}/meters/discovered", headers=headers).json()
    assert entry["reception"] == "none"


def test_switched_off_detection_claims_no_continuous_flow(
    client: TestClient, home: House, as_: Headers, session: Session
) -> None:
    flowing(session, home.bath_point)
    headers = as_(MANAGE, READ)
    client.put(f"{API}/meter-settings", headers=headers, json=SETTINGS)
    body = client.get(f"{API}/meter-points/{home.bath_point.id}", headers=headers).json()
    assert (body["continuous_flow"], body["flow_alert"]) == (None, False)


def test_a_date_outside_the_calendar_is_refused(
    client: TestClient, home: House, as_: Headers
) -> None:
    url = f"{API}/meter-points/{home.bath_point.id}/consumption?date=1800-01-01"
    assert client.get(url, headers=as_(READ)).status_code == 422


def test_a_meter_cannot_be_assigned_twice(
    client: TestClient, home: House, as_: Headers, inbox: metering.MeterInbox
) -> None:
    response = client.post(f"{API}/meter-points", headers=as_(MANAGE), json={
        "discovered_id": found(inbox, number=BATH_NUMBER), "name": "Again",
    })
    assert response.status_code == 409, response.text


def test_the_new_meter_measures_the_same_thing(
    client: TestClient, home: House, as_: Headers, inbox: metering.MeterInbox
) -> None:
    response = client.post(
        f"{API}/meter-points/{home.bath_point.id}/replace", headers=as_(MANAGE),
        json={"discovered_id": found(inbox, kind="hot_water"), "end_value": "101"},
    )
    assert response.status_code == 422, response.text


def test_a_removed_point_is_neither_replaced_nor_removed_again(
    client: TestClient, home: House, as_: Headers, inbox: metering.MeterInbox
) -> None:
    headers = as_(MANAGE)
    url = f"{API}/meter-points/{home.bath_point.id}"
    assert client.delete(f"{url}?keep_values=true", headers=headers).status_code == 204
    assert client.delete(f"{url}?keep_values=true", headers=headers).status_code == 409
    response = client.post(
        f"{url}/replace", headers=headers,
        json={"discovered_id": found(inbox), "end_value": "101"},
    )
    assert response.status_code == 409, response.text


def test_a_busy_database_changes_nothing(
    client: TestClient, home: House, as_: Headers, monkeypatch: pytest.MonkeyPatch
) -> None:
    class Busy(Exception):
        sqlite_errorcode = 5

    def fail(_session: Session) -> None:
        raise OperationalError("write", {}, Busy("database is locked"))

    headers = as_(MANAGE)
    monkeypatch.setattr(meter_management, "claim_setting", fail)
    response = client.put(f"{API}/meter-settings", headers=headers, json=SETTINGS)
    assert response.status_code == 409, response.text

    def broken(_session: Session) -> None:
        raise OperationalError("write", {}, Exception("disk I/O error"))

    monkeypatch.setattr(meter_management, "claim_setting", broken)
    with pytest.raises(OperationalError):
        client.put(f"{API}/meter-settings", headers=headers, json=SETTINGS)
