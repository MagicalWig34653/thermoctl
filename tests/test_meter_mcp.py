"""MCP tools of the water meters (card 0E1BC613): each with its right and without."""

from collections.abc import Callable
from contextlib import nullcontext

import pytest
from sqlalchemy.orm import Session

from tests.meter_fixtures import (
    FOUND_NUMBER,
    D,
    House,
    flowing,
    found,
    house,
    point_meter,
    token,
)
from thermoctl.domain.authz import Forbidden
from thermoctl.mcp import server
from thermoctl.services import meter_management, metering

READ, MANAGE = ("meter.read", None), ("meter.manage", None)
SETTINGS = {
    "flow_alert_enabled": False, "flow_alert_hours": 12, "cutoff_month": 6, "cutoff_day": 30,
    "reading_retention_days": 60, "day_retention_days": 400,
}


@pytest.fixture
def home(session: Session) -> House:
    return house(session)


Call = Callable[[str], object]


def read_tools(session: Session, home: House) -> dict[str, Call]:
    point = home.bath_point.id
    return {
        "list_meter_points": lambda t: server.list_meter_points(session, t),
        "read_consumption": lambda t: server.read_consumption(session, t, point),
        "acknowledge_flow": lambda t: server.acknowledge_flow(session, t, point, "all_ok"),
    }


def manage_tools(session: Session, home: House, inbox: metering.MeterInbox) -> dict[str, Call]:
    point, discovered = home.bath_point.id, found(inbox)
    return {
        "list_discovered_meters": lambda t: server.list_discovered_meters(session, t, inbox),
        "dismiss_discovered_meter": lambda t: server.dismiss_discovered_meter(
            session, t, discovered, inbox
        ),
        "adopt_meter": lambda t: server.adopt_meter(session, t, discovered, "New", inbox),
        "update_meter_point": lambda t: server.update_meter_point(
            session, t, point, "Renamed", home.bath.id
        ),
        "replace_meter": lambda t: server.replace_meter(
            session, t, point, discovered, D("101"), inbox
        ),
        "remove_meter_point": lambda t: server.remove_meter_point(session, t, point, True),
        "read_meter_settings": lambda t: server.read_meter_settings(session, t),
        "set_meter_settings": lambda t: server.set_meter_settings(session, t, **SETTINGS),
    }


def test_read_tools_need_meter_read(session: Session, home: House) -> None:
    plaintext = token(session, "other", ("zone.read", None), ("device.manage", None))
    for call in read_tools(session, home).values():
        with pytest.raises(Forbidden, match="meter.read"):
            call(plaintext)


def test_manage_tools_need_meter_manage(session: Session, home: House) -> None:
    plaintext = token(session, "reader", READ, ("zone.read", None), ("device.manage", None))
    inbox = metering.MeterInbox()
    for call in manage_tools(session, home, inbox).values():
        with pytest.raises(Forbidden, match="meter.manage"):
            call(plaintext)
    assert len(inbox.entries()) == 1
    assert home.bath_point.name == "Cold water bath"


def test_meter_manage_alone_yields_no_consumption(session: Session, home: House) -> None:
    flowing(session, home.bath_point)
    plaintext = token(session, "manager", MANAGE)
    bath = server.list_meter_points(session, plaintext)[0]
    assert (bath["consumption_visible"], bath["reading"], bath["continuous_flow"]) == (
        False, None, None,
    )
    for call in (
        read_tools(session, home)["read_consumption"],
        read_tools(session, home)["acknowledge_flow"],
    ):
        with pytest.raises(Forbidden, match="meter.read"):
            call(plaintext)


def test_a_reader_of_one_room_reads_only_there(session: Session, home: House) -> None:
    plaintext = token(session, "tenant", ("meter.read", home.bath.id))
    assert [p["id"] for p in server.list_meter_points(session, plaintext)] == [home.bath_point.id]
    month = server.read_consumption(session, plaintext, home.bath_point.id, "month", "2026-06-15")
    assert month["total"] == "0.200"
    with pytest.raises(LookupError):
        server.read_consumption(session, plaintext, home.flat_point.id)


def test_acknowledging_over_mcp(session: Session, home: House) -> None:
    flowing(session, home.bath_point)
    plaintext = token(session, "tenant", ("meter.read", home.bath.id))
    result = server.acknowledge_flow(session, plaintext, home.bath_point.id, "remind_tomorrow")
    assert result["flow_alert"] is False


def test_the_whole_administration_over_mcp(session: Session, home: House) -> None:
    plaintext = token(session, "manager", MANAGE)
    inbox = metering.MeterInbox()
    discovered = found(inbox, value="4711.125")

    listed = server.list_discovered_meters(session, plaintext, inbox)
    assert [e["meter_number"] for e in listed] == [FOUND_NUMBER]
    assert "4711" not in str(listed)

    adopted = server.adopt_meter(session, plaintext, discovered, "Warm water", inbox)
    point_id = adopted["id"]
    assert adopted["meter_number"] == FOUND_NUMBER and "4711" not in str(adopted)

    renamed = server.update_meter_point(session, plaintext, point_id, "Kitchen", home.kitchen.id)
    assert (renamed["name"], renamed["zone_id"]) == ("Kitchen", home.kitchen.id)

    next_id = found(inbox, number="FFFF0002", value="1.000")
    replaced = server.replace_meter(
        session, plaintext, point_id, next_id, D("4712"), inbox
    )
    assert replaced["meter_number"] == "FFFF0002"
    assert point_meter(session, meter_management.point_row(session, point_id)).start_value == 1

    assert server.remove_meter_point(session, plaintext, point_id, False) == {
        "removed": point_id
    }
    assert server.set_meter_settings(session, plaintext, **SETTINGS) == SETTINGS
    assert server.read_meter_settings(session, plaintext) == SETTINGS

    last = found(inbox, number="FFFF0003")
    assert server.dismiss_discovered_meter(session, plaintext, last, inbox) == {
        "dismissed": last
    }
    assert server.list_discovered_meters(session, plaintext, inbox) == []


def test_a_process_without_the_receiver_says_so(session: Session, home: House) -> None:
    plaintext = token(session, "manager", MANAGE)
    with pytest.raises(meter_management.MeterError, match="thermoctl-Dienst"):
        server.list_discovered_meters(session, plaintext, None)


def test_every_registered_tool_reaches_its_function(
    session: Session, home: House, monkeypatch: pytest.MonkeyPatch
) -> None:
    flowing(session, home.bath_point)
    inbox = metering.MeterInbox()
    tools: dict = {}

    class Recorder:
        def tool(self, name: str | None = None):  # type: ignore[no-untyped-def]
            def decorate(function):  # type: ignore[no-untyped-def]
                tools[name] = function
                return function

            return decorate

    plaintext = token(session, "both", MANAGE, READ)
    monkeypatch.setattr(server, "session_scope", lambda _factory: nullcontext(session))
    server._register_tools(Recorder(), object(), plaintext, inbox)  # type: ignore[arg-type]
    point = home.bath_point.id

    assert len(tools["list_meter_points"]()) == 2
    assert tools["read_consumption"](point, "month")["period"] == "month"
    assert tools["acknowledge_flow"](point, "all_ok")["flow_alert"] is False
    first, second = found(inbox), found(inbox, number="FFFF0002")
    assert len(tools["list_discovered_meters"]()) == 2
    assert tools["dismiss_discovered_meter"](first) == {"dismissed": first}
    adopted = tools["adopt_meter"](second, "Warm water")
    assert tools["update_meter_point"](adopted["id"], "Kitchen", None)["name"] == "Kitchen"
    third = found(inbox, number="FFFF0003")
    assert tools["replace_meter"](adopted["id"], third, D("43"))["meter_number"] == "FFFF0003"
    assert tools["remove_meter_point"](adopted["id"], False) == {"removed": adopted["id"]}
    assert tools["set_meter_settings"](**SETTINGS) == SETTINGS
    assert tools["read_meter_settings"]() == SETTINGS


def test_the_registered_tools_reach_the_shared_inbox(session: Session, home: House) -> None:
    """The HTTP app hands the running service's inbox to the tools."""
    import asyncio

    inbox = metering.MeterInbox()
    found(inbox)
    mcp = server._mcp_server_class()("thermoctl")
    plaintext = token(session, "manager", MANAGE)
    original = server.session_scope
    server.session_scope = lambda _factory: nullcontext(session)  # type: ignore[assignment]
    try:
        server._register_tools(mcp, object(), plaintext, inbox)  # type: ignore[arg-type]
        result = asyncio.run(mcp.call_tool("list_discovered_meters", {}))  # type: ignore[attr-defined]
    finally:
        server.session_scope = original
    assert FOUND_NUMBER in str(result)
