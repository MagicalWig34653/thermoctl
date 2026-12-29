"""Fühler- und Zonenwerte nur an passende Felder (Karte 1EBA8B21, Linos Frage 54F1B44A).

Ein Gerät mit Ventil, Stellantrieb oder Relais bekommt keinen solchen Wert; ein Feld nimmt ihn
nur in seiner Einheit. Bestehende Fehlgriffe bleiben gespeichert, werden aber nicht gesendet
und auf „Bediengeräte“ gemeldet; Kanäle ohne Platz auf der Seite stehen dort eigens.
"""
# ruff: noqa: E501, F811

from datetime import timedelta
from decimal import Decimal
from typing import Any

import pytest
from sqlalchemy.orm import Session

from tests.helpers import create_device, create_zone_state
from tests.test_display_channel_snzb02ul import JETZT, _reading
from tests.test_ui_api_devices import (  # noqa: F401  (`world` ist eine Fixture)
    Als,
    World,
    _assign,
    _call,
    _fehler,
    _manage,
    _with,
    world,
)
from thermoctl.db.models.device import (
    ControllerChannel,
    Device,
    DeviceProperty,
    ZoneTemperatureSource,
)
from thermoctl.db.models.lookup import ChannelKind
from thermoctl.domain.wall_controller import set_binding
from thermoctl.domain.wall_controller_channels import (
    NOT_SENT_EXTERNAL,
    ControllerChannelError,
    configure_channel,
    display_state,
)
from thermoctl.services.publishing import (
    PublicationState,
    _send_controller_channels,
    send_display_values_on_report,
)
from thermoctl.web.shared.controllers import field_label

SOURCE_KINDS = ["sensor_temperature", "sensor_humidity", "zone_temperature", "zone_setpoint"]


def _field(session: Session, device: Device, name: str, unit: str | None = "°C", **flags: bool) -> DeviceProperty:
    prop = DeviceProperty(
        device_id=device.id, name=name, value_type="numeric", unit=unit,
        is_readable=flags.get("readable", False), is_writable=flags.get("writable", True),
    )
    session.add(prop)
    session.flush()
    return prop


def _controller(session: Session, world: World, name: str, *capabilities: str) -> Device:
    device = create_device(session, name)
    if capabilities:
        _with(session, device, *capabilities)
    _assign(session, world.a, device, "controller")
    return device


def _kind(session: Session, code: str) -> int:
    kind = session.query(ChannelKind).filter_by(code=code).one()
    return int(kind.id)


def _stored(session: Session, device: Device, name: str, kind: str, world: World, direction: str = "write") -> ControllerChannel:
    """Ein Kanal, wie er vor dieser Prüfung angelegt werden konnte."""
    channel = ControllerChannel(
        device_id=device.id, property_name=name, direction=direction, kind_id=_kind(session, kind),
        zone_id=world.a.id if kind.startswith(("zone", "operating")) else None,
        source_device_id=world.sensor.id if kind.startswith("sensor") else None,
    )
    session.add(channel)
    session.flush()
    return channel


def _configure(session: Session, world: World, device: Device, name: str, kind: str) -> None:
    configure_channel(
        session, device, name, "write", kind,
        zone_id=world.a.id, source_device_id=world.sensor.id,
    )


@pytest.mark.parametrize("capability_code", ["valve_position", "setpoint", "thermostat", "switch"])
@pytest.mark.parametrize("kind", SOURCE_KINDS)
def test_a_device_that_moves_something_gets_no_sensor_or_zone_value(
    session: Session, world: World, capability_code: str, kind: str
) -> None:
    device = _controller(session, world, "ventil-regler", capability_code)
    _field(session, device, "external_temperature", "%" if kind == "sensor_humidity" else "°C")
    with pytest.raises(ControllerChannelError, match="Ventil|Luftfeuchtigkeit"):
        _configure(session, world, device, "external_temperature", kind)
    assert session.query(ControllerChannel).count() == 0


@pytest.mark.parametrize("kind", ["zone_temperature", "zone_setpoint", "sensor_temperature"])
@pytest.mark.parametrize(("unit", "named"), [("%", "in %"), (None, "keine Einheit")])
def test_a_field_takes_a_value_only_in_its_own_unit(
    session: Session, world: World, kind: str, unit: str | None, named: str
) -> None:
    device = _controller(session, world, "wandanzeige")
    _field(session, device, "feld", unit)
    with pytest.raises(ControllerChannelError, match=named):
        _configure(session, world, device, "feld", kind)


@pytest.mark.parametrize("kind", ["zone_temperature", "zone_setpoint", "sensor_temperature"])
def test_a_display_without_anything_moving_still_takes_a_temperature(
    session: Session, world: World, kind: str
) -> None:
    device = _controller(session, world, "wandanzeige", "temperature")
    _field(session, device, "display_value")
    _configure(session, world, device, "display_value", kind)
    assert session.query(ControllerChannel).count() == 1


def test_a_fixed_value_is_not_touched_by_this_rule(session: Session, world: World) -> None:
    device = _controller(session, world, "ventil-regler", "thermostat")
    _field(session, device, "child_lock_level", None)
    configure_channel(session, device, "child_lock_level", "write", "fixed", fixed_number=Decimal("1"))


def test_reading_a_dial_of_a_thermostat_is_still_allowed(session: Session, world: World) -> None:
    device = _controller(session, world, "wandregler", "thermostat")
    _field(session, device, "dial", None, readable=True, writable=False)
    configure_channel(session, device, "dial", "read", "zone_setpoint", zone_id=world.a.id)


class _Client:
    def __init__(self) -> None:
        self.messages: list[tuple[str, str]] = []

    async def publishing(self, topic: str, payload: str, **_: Any) -> bool:
        self.messages.append((topic, payload))
        return True


@pytest.mark.anyio
async def test_an_old_wrong_channel_stays_stored_but_is_not_sent(session: Session, world: World) -> None:
    valve = _controller(session, world, "ventil-regler", "thermostat")
    _field(session, valve, "remote_temperature")
    channel = _stored(session, valve, "remote_temperature", "sensor_temperature", world)
    _reading(session, world.sensor, "21.4", JETZT - timedelta(minutes=1))
    client = _Client()
    assert await _send_controller_channels(session, client, PublicationState(), "z2m", JETZT) == 0
    assert await send_display_values_on_report(session, client, PublicationState(), "z2m", valve.id, JETZT) == 0
    assert client.messages == []
    kind = session.get(ChannelKind, channel.kind_id)
    assert kind is not None
    state = display_state(session, channel, kind, JETZT, None)
    assert state.state == "not_sent" and "Ventil" in state.text
    assert session.query(ControllerChannel).count() == 1


@pytest.mark.anyio
async def test_a_sensor_channel_on_a_field_the_device_no_longer_reports_is_not_sent(
    session: Session, world: World
) -> None:
    device = _controller(session, world, "wandanzeige")
    _stored(session, device, "weg", "sensor_temperature", world)
    _reading(session, world.sensor, "21.4", JETZT - timedelta(minutes=1))
    client = _Client()
    await _send_controller_channels(session, client, PublicationState(), "z2m", JETZT)
    assert client.messages == []


def _page(client: Any) -> dict[str, Any]:
    response = client.get("/ui-api/controllers")
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


def test_the_page_reports_an_old_wrong_channel_at_its_field(
    client_als: Als, world: World, session: Session
) -> None:
    valve = _controller(session, world, "ventil-regler", "thermostat")
    _field(session, valve, "occupied_heating_setpoint")
    _field(session, valve, "display_value")
    _stored(session, valve, "occupied_heating_setpoint", "zone_setpoint", world)
    create_zone_state(session, world.a)
    body = _page(_manage(client_als, world.a))
    (controller,) = [c for c in body["controllers"] if c["id"] == valve.id]
    (channel,) = controller["channels"]
    assert channel["note"].startswith("Nicht gesendet: ") and "Ventil" in channel["note"]
    assert body["orphaned"] == []


def test_channels_without_a_place_on_the_page_are_listed_and_can_be_removed(
    client_als: Als, world: World, session: Session
) -> None:
    # Kein Bediengerät mehr (nur noch Aktor) -- die Seite führt das Gerät nicht auf.
    former = create_device(session, "frueher-bediengeraet")
    _assign(session, world.a, former, "actuator")
    _field(session, former, "remote_temperature")
    _stored(session, former, "remote_temperature", "sensor_temperature", world)
    # Bediengerät, dessen Feld verschwunden ist.
    panel = _controller(session, world, "wandanzeige")
    _stored(session, panel, "weg", "zone_setpoint", world)
    # Lesekanal eines Geräts ohne Rolle: Er bleibt gemeldet.
    loose = create_device(session, "ohne-zuordnung")
    reading = _stored(session, loose, "dial", "zone_setpoint", world, "read")

    client = _manage(client_als, world.a)
    orphaned = {o["device_name"]: o for o in _page(client)["orphaned"]}
    assert set(orphaned) == {"frueher-bediengeraet", "wandanzeige"}
    assert "Aktor" in orphaned["frueher-bediengeraet"]["note"]
    assert "meldet dieses Feld nicht" in orphaned["wandanzeige"]["note"]
    assert orphaned["wandanzeige"]["manageable"] is True
    assert session.query(ControllerChannel).count() == 3  # gemeldet, nicht gelöscht

    response = _call(client, "POST", "/ui-api/controllers/channel/remove", {"channel_id": orphaned["wandanzeige"]["id"]})
    assert response.status_code == 200, response.text
    assert [o["device_name"] for o in response.json()["orphaned"]] == ["frueher-bediengeraet"]
    # Ein Gerät in keinem Raum sieht nur, wer die Geräte anlagenweit lesen darf.
    _fehler(_call(client, "POST", "/ui-api/controllers/channel/remove", {"channel_id": reading.id}), 404, "not_found")
    everywhere = client_als([("device.read", None), ("device.manage", None), ("zone.read", None)])
    entry = {o["device_name"]: o for o in _page(everywhere)["orphaned"]}["ohne-zuordnung"]
    assert entry["direction"] == "read" and "wirkt wieder, sobald" in entry["note"]


def test_a_foreign_or_read_only_channel_cannot_be_removed(
    client_als: Als, world: World, session: Session
) -> None:
    former = create_device(session, "frueher")
    _assign(session, world.a, former, "actuator")
    channel = _stored(session, former, "weg", "sensor_temperature", world)

    foreign = _manage(client_als, world.b)
    assert _page(foreign)["orphaned"] == []
    _fehler(_call(foreign, "POST", "/ui-api/controllers/channel/remove", {"channel_id": channel.id}), 404, "not_found")
    reader = client_als([("device.read", world.a.id), ("zone.read", world.a.id)])
    assert _page(reader)["orphaned"][0]["manageable"] is False
    _fehler(_call(reader, "POST", "/ui-api/controllers/channel/remove", {"channel_id": channel.id}), 404, "not_found")
    assert session.query(ControllerChannel).count() == 1


def test_a_read_channel_into_a_foreign_room_needs_that_room_too(
    client_als: Als, world: World, session: Session
) -> None:
    former = create_device(session, "frueher")
    _assign(session, world.b, former, "actuator")
    channel = _stored(session, former, "dial", "zone_setpoint", world, "read")  # Zielraum a
    only_b = _manage(client_als, world.b)
    (entry,) = _page(only_b)["orphaned"]
    assert entry["manageable"] is False and world.a.name not in str(entry)
    _fehler(_call(only_b, "POST", "/ui-api/controllers/channel/remove", {"channel_id": channel.id}), 404, "not_found")


@pytest.mark.anyio
@pytest.mark.parametrize("kind", ["sensor_temperature", "fixed"])
@pytest.mark.parametrize("field", ["gone", "read_only"])
async def test_nothing_is_sent_to_a_field_that_is_gone_or_no_longer_writable(
    session: Session, world: World, kind: str, field: str
) -> None:
    device = _controller(session, world, "wandanzeige")
    if field == "read_only":
        _field(session, device, "remote_temperature", readable=True, writable=False)
    channel = _stored(session, device, "remote_temperature", kind, world)
    if kind == "fixed":
        channel.fixed_number = Decimal("20")
    _reading(session, world.sensor, "21.4", JETZT - timedelta(minutes=1))
    client = _Client()
    await _send_controller_channels(session, client, PublicationState(), "z2m", JETZT)
    await send_display_values_on_report(session, client, PublicationState(), "z2m", device.id, JETZT)
    assert client.messages == []


def test_a_room_where_the_device_only_measures_cannot_remove_its_channel(
    client_als: Als, world: World, session: Session
) -> None:
    panel = _controller(session, world, "wandanzeige")  # Bediengerät in a
    session.add(ZoneTemperatureSource(zone_id=world.b.id, device_id=panel.id, sort_order=0))
    _field(session, panel, "display_value")
    listed = _stored(session, panel, "display_value", "sensor_temperature", world)
    gone = _stored(session, panel, "weg", "sensor_temperature", world)
    only_b = _manage(client_als, world.b)
    assert _page(only_b)["orphaned"] == []
    for channel in (listed, gone):
        _fehler(_call(only_b, "POST", "/ui-api/controllers/channel/remove", {"channel_id": channel.id}), 404, "not_found")
    assert session.query(ControllerChannel).count() == 2


def test_the_page_says_that_nothing_is_published_to_an_external_device(
    client_als: Als, world: World, session: Session
) -> None:
    display = _controller(session, world, "fremde-anzeige")
    display.is_external_zigbee = True
    _field(session, display, "display_value")
    _stored(session, display, "display_value", "zone_temperature", world)
    body = _page(_manage(client_als, world.a))
    (controller,) = [c for c in body["controllers"] if c["id"] == display.id]
    (channel,) = controller["channels"]
    assert channel["note"] == NOT_SENT_EXTERNAL


# -- Nachforderung Abnahme f-382ad803 ----------------------------------------------------


def _property_json(body: dict[str, Any], device: Device, name: str) -> dict[str, Any]:
    (controller,) = [c for c in body["controllers"] if c["id"] == device.id]
    (found,) = [p for p in controller["properties"] if p["name"] == name]
    return dict(found)


def test_the_page_offers_only_sources_the_field_would_accept(
    client_als: Als, world: World, session: Session
) -> None:
    valve = _controller(session, world, "ventil-regler", "thermostat")
    _field(session, valve, "occupied_heating_setpoint")
    plain_device = _controller(session, world, "wandregler")
    _field(session, plain_device, "display_value")
    # Ein Anzeigegerät (Feuchte-Anzeige): Dort gilt zusätzlich die Anzeige-Regel (Entscheidungen
    # 2CAA18F4 und C4E86C49, Karte 4214B981) -- an die Anzeige nur ihr Messwert, kein fester Wert;
    # jedes übrige Feld ist eine Einstellung und nimmt nur einen festen Wert.
    display = _controller(session, world, "wandanzeige")
    _field(session, display, "display_value")
    _field(session, display, "remote_humidity", "%")
    body = _page(_manage(client_als, world.a))
    moving = _property_json(body, valve, "occupied_heating_setpoint")
    assert moving["write_kinds"] == ["fixed"]
    assert "Ventil" in moving["write_hint"] and "Fester Wert" in moving["write_hint"]
    plain = _property_json(body, plain_device, "display_value")
    assert plain["write_kinds"] == ["sensor_temperature", "zone_temperature", "zone_setpoint", "fixed"]
    assert plain["write_hint"] is None
    setting = _property_json(body, display, "display_value")
    assert setting["write_kinds"] == ["fixed"]
    assert setting["write_hint"].startswith("Einstellung des Geräts, kein Anzeigewert")
    humidity = _property_json(body, display, "remote_humidity")
    assert humidity["write_kinds"] == ["sensor_humidity"]
    assert humidity["write_hint"] is None  # kein „passt nicht“ unter einem richtigen Feld


def test_where_nothing_may_be_written_no_source_is_offered(
    client_als: Als, world: World, session: Session
) -> None:
    display = _controller(session, world, "wandanzeige")
    _field(session, display, "display_value")
    _assign(session, world.a, display, "actuator")
    entry = _property_json(_page(_manage(client_als, world.a)), display, "display_value")
    assert entry["write_kinds"] == []
    # Stelle und Ausweg nennt der Grund selbst (Karte 4214B981, B4) -- ein Ausweg, nicht zwei.
    assert f"Rolle Aktor in Zone „{world.a.display_name}“ entfernen" in entry["write_hint"]
    assert entry["write_hint"].count("Geräte & Zuordnung") == 1


def test_a_blocked_channel_says_where_it_can_be_changed(
    client_als: Als, world: World, session: Session
) -> None:
    display = _controller(session, world, "wandanzeige")
    _field(session, display, "remote_temperature")
    _stored(session, display, "remote_temperature", "sensor_temperature", world)
    _assign(session, world.a, display, "actuator")
    body = _page(_manage(client_als, world.a))
    (controller,) = [c for c in body["controllers"] if c["id"] == display.id]
    note = controller["channels"][0]["note"]
    assert f"in Zone „{world.a.display_name}“ als Aktor" in note and "Ausweg: Unter „Geräte & Zuordnung“" in note
    assert note.count("Geräte & Zuordnung") == 1


@pytest.mark.parametrize(
    ("name", "label"),
    [("remote_temperature", "Anzeige: Temperatur"), ("unbekannt_xy", "Weiteres Gerätefeld")],
)
def test_the_list_names_the_field_in_german(
    client_als: Als, world: World, session: Session, name: str, label: str
) -> None:
    former = create_device(session, "frueher")
    _assign(session, world.a, former, "actuator")
    _field(session, former, name)
    _stored(session, former, name, "sensor_temperature", world)
    (entry,) = _page(_manage(client_als, world.a))["orphaned"]
    assert entry["field_label"] == label
    assert "Ausweg: Unter „Geräte & Zuordnung“" in entry["note"]


@pytest.mark.parametrize(
    ("kind", "unit", "step"),
    [
        ("zone_setpoint", None, "Wähle"),
        ("fixed", "°C", "Trage"),
    ],
)
def test_a_rejection_says_what_to_do_next(
    session: Session, world: World, kind: str, unit: str | None, step: str
) -> None:
    device = _controller(session, world, "wandanzeige")
    _field(session, device, "feld", unit)
    with pytest.raises(ControllerChannelError, match=step):
        _configure(session, world, device, "feld", kind)


def test_a_device_without_any_role_is_told_to_become_a_controller_again(
    client_als: Als, world: World, session: Session
) -> None:
    """Ein Gerät, das etwas bewegen kann, braucht die Bediengeräte-Rolle; eines, das nichts bewegt,
    bekommt seinen Wert auch ohne Raum (Hotfix 3, Karte 4214B981) und wird nicht gesperrt."""
    former = create_device(session, "ohne-rolle")
    _with(session, former, "switch")
    _field(session, former, "remote_temperature")
    _stored(session, former, "remote_temperature", "sensor_temperature", world)
    display = create_device(session, "anzeige-ohne-raum")
    _field(session, display, "remote_temperature")
    _stored(session, display, "remote_temperature", "sensor_temperature", world)
    everywhere = client_als([("device.read", None), ("device.manage", None), ("zone.read", None)])
    notes = {e["device_name"]: e["note"] for e in _page(everywhere)["orphaned"]}
    assert "wieder als Bediengerät zuordnen" in notes["ohne-rolle"]
    assert "Bediengerät" not in (notes.get("anzeige-ohne-raum") or "")


@pytest.mark.parametrize(
    ("name", "label"),
    [("remote_temperature", "Anzeige: Temperatur"), ("unbekannt_xy", "Weiteres Gerätefeld")],
)
def test_a_field_has_the_same_name_in_the_device_area_as_in_the_list(
    client_als: Als, world: World, session: Session, name: str, label: str
) -> None:
    display = _controller(session, world, "wandanzeige")
    _field(session, display, name)
    entry = _property_json(_page(_manage(client_als, world.a)), display, name)
    assert entry["label"] == label


@pytest.mark.parametrize(
    ("minimum", "maximum", "unit", "text"),
    [
        ("5.0000", "30.0000", "°C", "5 bis 30 °C"),
        ("-2.5000", "2.5000", "K", "−2,5 bis 2,5 K"),
        ("0.0000", None, None, "ab 0"),
        (None, "100.0000", "%", "bis 100 %"),
        (None, None, "°C", None),
    ],
)
def test_the_page_gets_the_range_in_words(
    client_als: Als, world: World, session: Session,
    minimum: str | None, maximum: str | None, unit: str | None, text: str | None,
) -> None:
    display = _controller(session, world, "wandregler")
    prop = _field(session, display, "grenzfeld", unit)
    prop.min_value = None if minimum is None else Decimal(minimum)
    prop.max_value = None if maximum is None else Decimal(maximum)
    session.flush()
    entry = _property_json(_page(_manage(client_als, world.a)), display, "grenzfeld")
    assert entry["range_text"] == text


@pytest.mark.parametrize(
    ("name", "label"),
    [
        ("local_temperature", "Gemessene Temperatur"),
        ("local_temperature_calibration", "Temperatur-Korrektur"),
        ("current_heating_setpoint", "Heiz-Sollwert"),
        ("system_mode", "Betriebsart"),
        ("humidity", "Luftfeuchtigkeit"),
        ("battery", "Batterie"),
        ("linkquality", "Funkqualität"),
        ("child_lock", "Kindersicherung"),
    ],
)
def test_common_fields_have_everyday_names(name: str, label: str) -> None:
    assert field_label(name) == label


def test_unknown_fields_are_told_apart_without_their_technical_name(
    client_als: Als, world: World, session: Session
) -> None:
    display = _controller(session, world, "wandregler")
    _field(session, display, "zz_unbekannt", "K")
    _field(session, display, "aa_unbekannt", "K")
    page = _page(_manage(client_als, world.a))
    assert _property_json(page, display, "aa_unbekannt")["label"] == "Weiteres Gerätefeld 1"
    assert _property_json(page, display, "zz_unbekannt")["label"] == "Weiteres Gerätefeld 2"


def test_the_page_gets_the_step_as_one_types_it(
    client_als: Als, world: World, session: Session
) -> None:
    display = _controller(session, world, "wandregler")
    set_binding(session, display, "plus", "setpoint_up", Decimal("1.0"))
    session.flush()
    page = _page(_manage(client_als, world.a))
    (entry,) = [c for c in page["controllers"] if c["id"] == display.id]
    assert [b["step_text"] for b in entry["bindings"]] == ["1"]
