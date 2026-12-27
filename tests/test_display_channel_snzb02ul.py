"""Hotfix Karte 4214B981: SONOFF SNZB-02UL (E-Ink) zeigt einen fremden Temperaturwert an.

Das Gerät ist selbst ein Fühler und nimmt über `remote_temperature` (und `remote_humidity`)
einen Wert zur Anzeige an. Vorher ließ sich in der Gerätekarte keine Quelle daran andocken:
Der Eingang war gesperrt (kein Bediengerät), eine Linie Gerät → Gerät wurde nie gespeichert,
und der Zonen-Ausgang „Raumtemperatur" nahm nur den Istwert-Eingang eines Ventils an.

Geprüft wird je Fall: Zuordnung (Fühler oder Zonen-Isttemperatur an die Anzeige), Schreiben
(`remote_temperature` samt `remote_sensors_state: enable`), schlafendes Batteriegerät (Wert
beim nächsten Melden erneut, ohne Stau) und dass das Gerät nie Aktor wird.
"""
# ruff: noqa: E501, F811

import asyncio
import json
from datetime import datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from tests.helpers import create_device, create_zone_state, zone_mit_fuehler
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
from thermoctl.db.models.device import ControllerChannel, Device, DeviceProperty, ZoneDevice
from thermoctl.db.models.lookup import ChannelKind, DeviceRole
from thermoctl.db.models.measurement import Measurement
from thermoctl.db.models.state import DeviceCommand
from thermoctl.domain.device_assignment import CapabilityMissing, check_capability
from thermoctl.domain.device_classes import capabilities_from_exposes, properties_from_exposes
from thermoctl.domain.mapping_map import property_port_id, zone_port_id
from thermoctl.services.ingest import process_message
from thermoctl.services.publishing import (
    PublicationState,
    _send_controller_channels,
    send_display_values_on_report,
)

JETZT = datetime(2026, 12, 4, 16, 30)

# Auszug aus der Gerätebeschreibung von Zigbee2MQTT (`bridge/devices`) für den SNZB-02UL,
# Zugriffsbits wie dort: 1 = im Zustand gemeldet, 2 = setzbar, 4 = abfragbar.
SNZB02UL_EXPOSES: list[dict[str, object]] = [
    {"type": "numeric", "property": "battery", "access": 5, "unit": "%", "value_min": 0, "value_max": 100},
    {"type": "numeric", "property": "temperature", "access": 5, "unit": "°C"},
    {"type": "numeric", "property": "humidity", "access": 5, "unit": "%"},
    {"type": "enum", "property": "remote_sensors_state", "access": 3, "values": ["enable", "disable"]},
    {"type": "numeric", "property": "remote_temperature", "access": 3, "unit": "°C", "value_min": -20, "value_max": 60},
    {"type": "numeric", "property": "remote_humidity", "access": 3, "unit": "%", "value_min": 5, "value_max": 95},
    {"type": "numeric", "property": "comfort_temperature_min", "access": 7, "unit": "°C", "value_min": 0, "value_max": 50},
    {"type": "numeric", "property": "linkquality", "access": 1, "unit": "lqi"},
]


def _snzb(session: Session, name: str = "eink-bad") -> Device:
    """Ein SNZB-02UL, wie die Geräteliste ihn anlegt: Fähigkeiten und Eigenschaften aus den Exposes."""
    device = create_device(session, name)
    for code in sorted(capabilities_from_exposes(SNZB02UL_EXPOSES)):
        _with(session, device, code)
    for prop in properties_from_exposes(SNZB02UL_EXPOSES):
        session.add(
            DeviceProperty(
                device_id=device.id, name=prop.name, value_type=prop.value_type, unit=prop.unit,
                min_value=prop.min_value, max_value=prop.max_value,
                is_readable=prop.is_readable, is_writable=prop.is_writable,
            )
        )
    session.flush()
    return device


def _channels(session: Session, device: Device) -> list[tuple[str, str, str, int | None, int | None]]:
    session.expire_all()
    return [
        (c.property_name, c.direction, k.code, c.zone_id, c.source_device_id)
        for c, k in session.execute(
            select(ControllerChannel, ChannelKind)
            .join(ChannelKind, ChannelKind.id == ControllerChannel.kind_id)
            .where(ControllerChannel.device_id == device.id)
            .order_by(ControllerChannel.property_name)
        )
    ]


def _roles(session: Session, device: Device) -> set[str]:
    session.expire_all()
    return set(
        session.scalars(
            select(DeviceRole.code)
            .join(ZoneDevice, ZoneDevice.device_role_id == DeviceRole.id)
            .where(ZoneDevice.device_id == device.id)
        )
    )


def _reading(session: Session, device: Device, value: str, at: datetime) -> None:
    from tests.helpers import capability

    session.add(
        Measurement(
            device_id=device.id, capability_id=capability(session, "temperature").id,
            value_numeric=Decimal(value), measured_at=at, received_at=at,
        )
    )
    session.flush()


class Recorder:
    def __init__(self) -> None:
        self.messages: list[tuple[str, dict[str, object], bool]] = []

    async def publishing(self, topic: str, payload: str, *, switches: bool, retained: bool = False) -> bool:
        self.messages.append((topic, json.loads(payload), switches))
        return True


# ---- Gerät: Anzeige, nie Aktor -------------------------------------------------------------------


def test_the_snzb02ul_is_a_sensor_with_writable_display_values_and_never_an_actuator(
    session: Session, world: World
) -> None:
    capabilities = capabilities_from_exposes(SNZB02UL_EXPOSES)
    assert "temperature" in capabilities
    assert not capabilities & {"switch", "thermostat"}
    writable = {p.name for p in properties_from_exposes(SNZB02UL_EXPOSES) if p.is_writable}
    assert {"remote_temperature", "remote_humidity", "remote_sensors_state"} <= writable

    eink = _snzb(session)
    with pytest.raises(CapabilityMissing):
        check_capability(session, eink, "actuator")


# ---- Zuordnung in der Gerätekarte ----------------------------------------------------------------


def test_a_sensor_can_be_docked_to_the_display_in_the_device_map(
    client_als: Als, world: World, session: Session
) -> None:
    eink = _snzb(session)
    zone_mit_fuehler(session, world.a, eink)  # hängt als Messquelle im Wohnzimmer
    client = _manage(client_als, world.a)
    out_port = f"dev-{world.sensor.id}-temperature"
    in_port = property_port_id(eink.id, "remote_temperature")

    check = _call(client, "GET", "/ui-api/devices/map/check", params={"from_id": out_port, "to_id": in_port})
    assert check.status_code == 200, check.text
    assert check.json()["ok"] is True, check.json()

    response = _call(client, "POST", "/ui-api/devices/map/connect", {"from_id": out_port, "to_id": in_port})
    assert response.status_code == 200, response.text

    assert _channels(session, eink) == [("remote_temperature", "write", "sensor_temperature", None, world.sensor.id)]
    # Das Gerät wird Bediengerät (Anzeige), nie Aktor.
    assert _roles(session, eink) == {"controller"}

    graph = _call(client, "GET", "/ui-api/devices/map").json()
    lines = [c for c in graph["connections"] if c["in_port"] == in_port]
    assert len(lines) == 1
    assert lines[0]["out_port"] == out_port
    assert lines[0]["editable"] is True
    # Runde 2, B2: Alltagssprache statt Rohname.
    word = _port(graph, out_port)["label"]
    assert lines[0]["title"] == f"fuehler-a: {word} → eink-bad (Anzeige: Temperatur)"


def test_the_zone_actual_temperature_can_be_docked_to_the_display(
    client_als: Als, world: World, session: Session
) -> None:
    eink = _snzb(session)
    client = _manage(client_als, world.a)
    response = _call(
        client, "POST", "/ui-api/devices/map/connect",
        {"from_id": zone_port_id(world.a.id, "room_temperature"), "to_id": property_port_id(eink.id, "remote_temperature")},
    )
    assert response.status_code == 200, response.text
    assert _channels(session, eink) == [("remote_temperature", "write", "zone_temperature", world.a.id, None)]
    assert _roles(session, eink) == {"controller"}
    # Die Karte zeigt die Linie vom Zonen-Ausgang zur Anzeige, änderbar.
    in_port = property_port_id(eink.id, "remote_temperature")
    graph = _call(client, "GET", "/ui-api/devices/map").json()
    lines = [c for c in graph["connections"] if c["in_port"] == in_port]
    assert [(c["out_port"], c["editable"]) for c in lines] == [(zone_port_id(world.a.id, "room_temperature"), True)]


def test_the_map_draws_only_display_lines_it_can_place(
    client_als: Als, world: World, session: Session
) -> None:
    from thermoctl.domain.wall_controller_channels import configure_channel

    # Anzeige in einem Raum, den der Betrachter nicht sieht: keine Linie, kein fremder Raumname.
    hidden = _snzb(session, "eink-b")
    _assign(session, world.b, hidden, "controller")
    configure_channel(session, hidden, "remote_temperature", "write", "sensor_temperature", source_device_id=world.sensor.id)
    # Fester Wert auf der Anzeige und ein Schreibkanal ohne Anzeige-Eingang: Seite „Bediengeräte".
    # Den festen Wert an der Anzeige nimmt `configure_channel` seit Runde 3 nicht mehr an
    # (Entscheidung 2CAA18F4); ein gespeicherter aus der Zeit davor bleibt und wird nicht gezeichnet.
    shown = _snzb(session, "eink-a")
    _assign(session, world.a, shown, "controller")
    fixed_kind = session.scalar(select(ChannelKind).where(ChannelKind.code == "fixed"))
    assert fixed_kind is not None
    session.add(ControllerChannel(device_id=shown.id, property_name="remote_temperature", direction="write",
                                  kind_id=fixed_kind.id, fixed_number=Decimal("20")))
    session.flush()
    configure_channel(session, shown, "comfort_temperature_min", "write", "fixed", fixed_number=Decimal("18"))
    client = _manage(client_als, world.a)
    graph = _call(client, "GET", "/ui-api/devices/map").json()
    assert not [c for c in graph["connections"] if c["in_port"].startswith((f"dev-{hidden.id}-", f"dev-{shown.id}-"))]
    assert graph["connections"]  # die Messquelle des Wohnzimmers steht weiter da


def test_a_zone_without_a_measurement_source_cannot_feed_the_display(
    client_als: Als, world: World, session: Session
) -> None:
    eink = _snzb(session)
    zone_mit_fuehler(session, world.a, eink)
    client = _manage(client_als, world.a, world.b)  # Bad (b) hat keine Messquelle
    refused = _fehler(
        _connect(client, zone_port_id(world.b.id, "room_temperature"), property_port_id(eink.id, "remote_temperature")),
        422, "connection_rejected",
    )
    assert "keine Messquelle" in refused["detail"]
    assert _channels(session, eink) == []


def test_a_setpoint_output_of_a_device_is_no_measured_temperature(
    client_als: Als, world: World, session: Session
) -> None:
    eink = _snzb(session)
    zone_mit_fuehler(session, world.a, eink)
    knob = _with(session, create_device(session, "sollwertgeber"), "setpoint")
    client = _manage(client_als, world.a)
    refused = _fehler(
        _connect(client, f"dev-{knob.id}-setpoint", property_port_id(eink.id, "remote_temperature")),
        422, "connection_rejected",
    )
    assert "keine gemessene Temperatur" in refused["detail"]
    assert _channels(session, eink) == []


def test_a_display_that_is_an_actuator_elsewhere_gets_no_line(
    client_als: Als, world: World, session: Session
) -> None:
    eink = _snzb(session)
    zone_mit_fuehler(session, world.a, eink)
    _assign(session, world.b, eink, "actuator")  # Altbestand: irgendwo als Aktor eingetragen
    client = _manage(client_als, world.a)
    refused = _fehler(
        _connect(client, f"dev-{world.sensor.id}-temperature", property_port_id(eink.id, "remote_temperature")),
        422, "connection_rejected",
    )
    assert "nirgends Aktor" in refused["detail"]
    assert _channels(session, eink) == []


def test_a_source_the_viewer_may_not_read_is_not_found(
    client_als: Als, world: World, session: Session
) -> None:
    eink = _snzb(session)
    zone_mit_fuehler(session, world.a, eink)
    client = _manage(client_als, world.a)  # fuehler-b hängt in keinem Raum des Betrachters
    _fehler(
        _connect(client, f"dev-{world.sensor2.id}-temperature", property_port_id(eink.id, "remote_temperature")),
        404, "not_found",
    )
    assert _channels(session, eink) == []


def test_disconnecting_the_display_line_removes_only_the_channel(
    client_als: Als, world: World, session: Session
) -> None:
    eink = _snzb(session)
    zone_mit_fuehler(session, world.a, eink)
    client = _manage(client_als, world.a)
    in_port = property_port_id(eink.id, "remote_temperature")
    _call(client, "POST", "/ui-api/devices/map/connect", {"from_id": f"dev-{world.sensor.id}-temperature", "to_id": in_port})
    line = next(c for c in _call(client, "GET", "/ui-api/devices/map").json()["connections"] if c["in_port"] == in_port)

    gone = _call(client, "POST", "/ui-api/devices/map/disconnect", {"connection_id": line["id"]})
    assert gone.status_code == 200, gone.text
    assert _channels(session, eink) == []
    # Die Messquelle des Wohnzimmers bleibt, wie sie war.
    assert _call(client, "GET", "/ui-api/devices/map").json()["connections"]
    assert any(
        c["id"] == f"conn-{world.a.id}-temperature_source-{eink.id}"
        for c in _call(client, "GET", "/ui-api/devices/map").json()["connections"]
    )


def test_a_display_outside_every_manageable_room_is_refused_with_a_way_out(
    client_als: Als, world: World, session: Session
) -> None:
    eink = _snzb(session)  # in keinem Raum
    client = _manage(client_als, world.a)
    refused = _fehler(
        _call(client, "POST", "/ui-api/devices/map/connect",
              {"from_id": f"dev-{world.sensor2.id}-temperature", "to_id": property_port_id(eink.id, "remote_temperature")}),
        422, "connection_rejected",
    )
    assert "Raum" in refused["detail"]
    assert refused["detail"].startswith("„eink-bad“ und „fuehler-b“ hängen beide in keinem Raum, den Sie ändern dürfen."), refused
    assert "'" not in refused["detail"]
    assert _channels(session, eink) == []


# ---- Hotfix 2: Linos echte Belegung (Admin, Display als Messquelle, freier Fühler) -----------


def _free_sensor(session: Session, name: str = "aqara-flur") -> Device:
    """Ein Temperaturfühler, der in keinem Raum hängt (weder Messquelle noch Rolle)."""
    return _with(session, create_device(session, name), "temperature")


def test_an_admin_docks_a_sensor_from_no_room_to_the_display_that_measures_the_room(
    angemeldeter_client: object, world: World, session: Session
) -> None:
    """Linos Meldung 2: Das Display ist Messquelle des Raums, die Linie kommt von einem Fühler,
    der in keinem Raum hängt. Für einen Admin (anlagenweit `device.read`) ist jedes Gerät
    lesbar; früher galt nur ein Fühler als Quelle, der selbst in einem Raum hing."""
    eink = _snzb(session, "Sonoff Display")
    zone_mit_fuehler(session, world.b, eink)  # Display ist Messquelle im Bad
    fuehler = _free_sensor(session)
    out_port, in_port = f"dev-{fuehler.id}-temperature", property_port_id(eink.id, "remote_temperature")

    response = _connect(angemeldeter_client, out_port, in_port)
    assert response.status_code == 200, response.text  # type: ignore[attr-defined]
    assert _channels(session, eink) == [("remote_temperature", "write", "sensor_temperature", None, fuehler.id)]
    assert _roles(session, eink) == {"controller"}
    graph = _call(angemeldeter_client, "GET", "/ui-api/devices/map").json()  # type: ignore[arg-type]
    lines = [c for c in graph["connections"] if c["in_port"] == in_port]
    assert [(c["out_port"], c["editable"]) for c in lines] == [(out_port, True)]


def test_an_admin_docks_the_room_temperature_to_the_display_that_measures_the_room(
    angemeldeter_client: object, world: World, session: Session
) -> None:
    """Dieselbe Belegung, Linie von der Raumtemperatur (Ist-Temperatur) des Raums."""
    eink = _snzb(session, "Sonoff Display")
    zone_mit_fuehler(session, world.b, eink)
    response = _connect(
        angemeldeter_client, zone_port_id(world.b.id, "room_temperature"), property_port_id(eink.id, "remote_temperature")
    )
    assert response.status_code == 200, response.text  # type: ignore[attr-defined]
    assert _channels(session, eink) == [("remote_temperature", "write", "zone_temperature", world.b.id, None)]


def test_an_admin_connects_a_display_and_a_sensor_that_both_hang_in_no_room(
    angemeldeter_client: object, world: World, session: Session
) -> None:
    """Hotfix 3, Linos Ziel: Verbinden geht, egal ob die Geräte einem Raum zugeordnet sind.
    Weder Display noch Fühler hängen in einem Raum; der Admin verbindet trotzdem. Die Linie
    steht in Karte und Liste, lässt sich lösen, und der Wert geht hinaus."""
    eink = _snzb(session, "Sonoff Display")
    fuehler = _free_sensor(session)
    out_port, in_port = f"dev-{fuehler.id}-temperature", property_port_id(eink.id, "remote_temperature")

    check = _call(angemeldeter_client, "GET", "/ui-api/devices/map/check",  # type: ignore[arg-type]
                  params={"from_id": out_port, "to_id": in_port}).json()
    assert check["ok"] is True, check
    response = _connect(angemeldeter_client, out_port, in_port)
    assert response.status_code == 200, response.text  # type: ignore[attr-defined]
    assert _channels(session, eink) == [("remote_temperature", "write", "sensor_temperature", None, fuehler.id)]
    assert _roles(session, eink) == set()  # kein Raum erfunden

    line = _line(angemeldeter_client, in_port)
    assert (line["out_port"], line["editable"], line["zone_id"]) == (out_port, True, None)
    assert line["display_status"]["state"] != "not_sent", line  # type: ignore[index]

    gone = _call(angemeldeter_client, "POST", "/ui-api/devices/map/disconnect",  # type: ignore[arg-type]
                 {"connection_id": line["id"]})
    assert gone.status_code == 200, gone.text
    assert _channels(session, eink) == []


@pytest.mark.anyio
async def test_a_display_in_no_room_gets_the_value_of_a_sensor_in_no_room(
    session: Session, world: World
) -> None:
    """Der Versand: Ein Display ohne Raum bekommt den Wert wie eines mit Raum."""
    from thermoctl.domain.wall_controller_channels import configure_channel

    eink = _snzb(session)
    fuehler = _free_sensor(session)
    configure_channel(session, eink, "remote_temperature", "write", "sensor_temperature", source_device_id=fuehler.id)
    _reading(session, fuehler, "21.4", JETZT - timedelta(minutes=1))
    recorder = Recorder()
    await _send_controller_channels(session, recorder, PublicationState(), "zigbee2mqtt", JETZT)
    assert recorder.messages == [
        ("zigbee2mqtt/eink-bad/set", {"remote_temperature": 21.4, "remote_sensors_state": "enable"}, False)
    ]


def test_a_room_manager_cannot_see_a_line_between_devices_in_no_room(
    angemeldeter_client: object, client_als: Als, world: World, session: Session
) -> None:
    """Die Linie ohne Raum gehört dem anlagenweiten Recht: Ein Raumverwalter sieht und löst sie nicht."""
    eink = _snzb(session, "Sonoff Display")
    fuehler = _free_sensor(session)
    in_port = property_port_id(eink.id, "remote_temperature")
    assert _connect(angemeldeter_client, f"dev-{fuehler.id}-temperature", in_port).status_code == 200  # type: ignore[attr-defined]
    client = _manage(client_als, world.a)
    assert not [c for c in _map(client)["connections"] if c["in_port"] == in_port]  # type: ignore[attr-defined]
    channel_id = session.scalar(select(ControllerChannel.id).where(ControllerChannel.device_id == eink.id))
    refused = _call(client, "POST", "/ui-api/devices/map/disconnect", {"connection_id": f"chan-{channel_id}"})
    assert refused.status_code == 404, refused.text
    assert len(_channels(session, eink)) == 1


def test_a_source_the_viewer_may_not_read_is_named_with_the_next_step(
    client_als: Als, world: World, session: Session
) -> None:
    """Ein Raumverwalter ohne anlagenweites Leserecht: Der Fühler hängt in keinem seiner Räume.
    Weiter 404 (kein Zugriff auf fremde Geräte), aber die Meldung sagt, welcher und was tun."""
    eink = _snzb(session, "Sonoff Display")
    zone_mit_fuehler(session, world.a, eink)
    client = _manage(client_als, world.a)
    refused = _fehler(
        _connect(client, f"dev-{world.sensor2.id}-temperature", property_port_id(eink.id, "remote_temperature")),
        404, "not_found",
    )
    assert refused["detail"] == (
        "„fuehler-b“ hängt in keinem Raum, den Sie sehen dürfen, und kann deshalb nicht Quelle "
        "für „Sonoff Display“ sein. Wählen Sie einen Fühler aus Ihren Räumen oder die "
        "„Raumtemperatur“ eines Ihrer Räume als Quelle."
    ), refused
    _assert_sie_form(refused["detail"])
    assert _channels(session, eink) == []


def _assert_sie_form(text: str) -> None:
    """Die Gerätekarte redet durchgehend mit „Sie“ (Abnahme f-441837ae, B1)."""
    import re

    du = re.findall(r"\b(du|dich|dir|dein\w*|darfst|Zieh|Nimm|Löse|Wähle)\b", text)
    assert not du, (du, text)


def test_a_room_manager_hears_about_rights_when_display_and_sensor_are_outside_his_rooms(
    client_als: Als, world: World, session: Session
) -> None:
    """Raumverwalter: Hier ist das Recht wirklich die Grenze, also nennt die Meldung es."""
    eink = _snzb(session, "Sonoff Display")
    client = _manage(client_als, world.a)
    refused = _fehler(
        _connect(client, f"dev-{world.sensor2.id}-temperature", property_port_id(eink.id, "remote_temperature")),
        422, "connection_rejected",
    )
    graph = _call(client, "GET", "/ui-api/devices/map").json()
    word = _port(graph, f"dev-{eink.id}-temperature")["label"]
    assert refused["detail"] == (
        "„Sonoff Display“ und „fuehler-b“ hängen beide in keinem Raum, den Sie ändern dürfen. "
        f"Verbinden Sie zuerst „Sonoff Display“ ({word}) mit der „Messquelle“ eines Ihrer Räume "
        "oder wählen Sie statt des Fühlers die „Raumtemperatur“ eines Ihrer Räume als Quelle."
    ), refused
    _assert_sie_form(refused["detail"])


def test_plant_wide_read_reads_a_free_device_but_no_missing_one(session: Session, world: World) -> None:
    """Dieselbe Prüfung gilt für die Seite „Bediengeräte“: anlagenweit lesbar ist jedes Gerät,
    das es gibt; eine erfundene Nummer bleibt „nicht gefunden“, ein Raumrecht bleibt im Raum."""
    from fastapi import HTTPException

    from thermoctl.domain.principal import Principal
    from thermoctl.web.shared.controllers import require_readable_device

    fuehler = _free_sensor(session)
    admin = Principal(user_id=1, token_id=None, grants=frozenset({("device.read", None)}))
    require_readable_device(session, admin, fuehler.id)
    with pytest.raises(HTTPException):
        require_readable_device(session, admin, fuehler.id + 10_000)
    raum = Principal(user_id=1, token_id=None, grants=frozenset({("device.read", world.a.id)}))
    require_readable_device(session, raum, world.sensor.id)
    with pytest.raises(HTTPException):
        require_readable_device(session, raum, fuehler.id)


def test_a_switching_device_never_gets_a_display_line(
    client_als: Als, world: World, session: Session
) -> None:
    # Eine Steckdose mit beschreibbarem °C-Wert: Schalten heißt Aktor, also keine Anzeige.
    plug = world.plug
    session.add(
        DeviceProperty(device_id=plug.id, name="remote_temperature", value_type="numeric", unit="°C",
                       is_readable=False, is_writable=True)
    )
    session.flush()
    _assign(session, world.a, plug, "actuator")
    client = _manage(client_als, world.a)
    refused = _fehler(
        _call(client, "POST", "/ui-api/devices/map/connect",
              {"from_id": f"dev-{world.sensor.id}-temperature", "to_id": property_port_id(plug.id, "remote_temperature")}),
        422, "connection_rejected",
    )
    assert "Aktor" in refused["detail"]
    assert _channels(session, plug) == []


def _connect(client: object, out: str, inp: str) -> object:
    return _call(client, "POST", "/ui-api/devices/map/connect", {"from_id": out, "to_id": inp})  # type: ignore[arg-type]


def test_calibration_and_comfort_limits_never_become_display_inputs(
    client_als: Als, world: World, session: Session
) -> None:
    # Kreuzreview: Eine Linie auf `temperature_calibration` verfälschte die Messung der Zone um
    # die Quelltemperatur. Anzeige ist nur, was zum Ablesen da ist (`remote_*`).
    eink = _snzb(session)
    session.add(DeviceProperty(device_id=eink.id, name="temperature_calibration", value_type="numeric",
                               unit="°C", is_readable=True, is_writable=True))
    session.flush()
    zone_mit_fuehler(session, world.a, eink)
    client = _manage(client_als, world.a)
    out = f"dev-{world.sensor.id}-temperature"
    # Erst die echte Anzeige: Danach ist das Gerät Bediengerät, die übrigen °C-Felder sind offen sichtbar.
    assert _connect(client, out, property_port_id(eink.id, "remote_temperature")).status_code == 200  # type: ignore[attr-defined]
    for name in ("temperature_calibration", "comfort_temperature_min"):
        for source in (out, f"dev-{eink.id}-temperature", zone_port_id(world.a.id, "room_temperature")):
            response = _connect(client, source, property_port_id(eink.id, name))
            assert response.status_code == 422, (name, source, response.text)  # type: ignore[attr-defined]
    assert [c[0] for c in _channels(session, eink)] == ["remote_temperature"]


@pytest.mark.parametrize("capability_code", ["setpoint", "valve_position", "switch", "thermostat"])
def test_a_device_that_moves_or_regulates_never_gets_a_display_line(
    client_als: Als, world: World, session: Session, capability_code: str
) -> None:
    # Ein Ventil, das `_is_thermostat` nicht erkennt (nur `current_heating_setpoint`), hat nur
    # `setpoint`; eine nicht zugeordnete Steckdose ist noch kein Aktor. Beides bleibt gesperrt.
    device = _with(session, create_device(session, f"geraet-{capability_code}"), capability_code)
    for name in ("remote_temperature", "current_heating_setpoint"):
        session.add(DeviceProperty(device_id=device.id, name=name, value_type="numeric", unit="°C",
                                   is_readable=True, is_writable=True))
    session.flush()
    client = _manage(client_als, world.a)
    for slot in ("room_temperature", "setpoint"):
        for name in ("remote_temperature", "current_heating_setpoint"):
            response = _connect(client, zone_port_id(world.a.id, slot), property_port_id(device.id, name))
            if capability_code != "thermostat":
                assert response.status_code in (409, 422), (slot, name, response.text)  # type: ignore[attr-defined]
    # Ein erkanntes Thermostat nimmt Raumtemperatur und Sollwert als Ventil über die Zone an
    # (selbstregelnd) -- das ist der Ventilweg, kein Anzeigekanal und kein Bediengerät.
    assert _channels(session, device) == []
    assert "controller" not in _roles(session, device)


def test_a_display_fed_from_a_room_the_viewer_cannot_change_is_not_overwritten(
    client_als: Als, world: World, session: Session
) -> None:
    from thermoctl.domain.wall_controller_channels import configure_channel

    eink = _snzb(session)
    zone_mit_fuehler(session, world.a, eink)
    _assign(session, world.b, eink, "controller")
    create_zone_state(session, world.b).temperature_c = Decimal("19.0")
    configure_channel(session, eink, "remote_temperature", "write", "zone_temperature", zone_id=world.b.id)
    client = _manage(client_als, world.a)  # verwaltet nur Zone a
    refused = _fehler(
        _connect(client, f"dev-{world.sensor.id}-temperature", property_port_id(eink.id, "remote_temperature")),
        422, "connection_rejected",
    )
    assert "schon einen Wert" in refused["detail"]
    assert refused["detail"].startswith("„eink-bad“ zeigt über „Anzeige: Temperatur“ schon einen Wert an."), refused
    _assert_sie_form(refused["detail"])
    assert "'" not in refused["detail"]
    assert _channels(session, eink) == [("remote_temperature", "write", "zone_temperature", world.b.id, None)]


# ---- Schreiben -----------------------------------------------------------------------------------


@pytest.mark.anyio
async def test_the_display_value_is_sent_with_the_remote_display_switched_on(
    session: Session, world: World
) -> None:
    eink = _snzb(session)
    _assign(session, world.a, eink, "controller")
    from thermoctl.domain.wall_controller_channels import configure_channel

    configure_channel(session, eink, "remote_temperature", "write", "sensor_temperature", source_device_id=world.sensor.id)
    _reading(session, world.sensor, "21.4", JETZT - timedelta(minutes=1))
    state, recorder = PublicationState(), Recorder()

    await _send_controller_channels(session, recorder, state, "zigbee2mqtt", JETZT)
    assert recorder.messages == [
        ("zigbee2mqtt/eink-bad/set", {"remote_temperature": 21.4, "remote_sensors_state": "enable"}, False)
    ]
    # Der Schalter steht vor dem Wert: Zigbee2MQTT arbeitet die Schlüssel der Reihe nach ab.
    assert list(recorder.messages[0][1]) == ["remote_sensors_state", "remote_temperature"]
    # Unverändert: nichts erneut.
    await _send_controller_channels(session, recorder, state, "zigbee2mqtt", JETZT)
    assert len(recorder.messages) == 1


@pytest.mark.anyio
async def test_an_own_channel_on_remote_sensors_state_wins_over_the_automatic_enable(
    session: Session, world: World
) -> None:
    eink = _snzb(session)
    _assign(session, world.a, eink, "controller")
    from thermoctl.domain.wall_controller_channels import configure_channel

    create_zone_state(session, world.a).temperature_c = Decimal("20.5")
    session.flush()
    configure_channel(session, eink, "remote_temperature", "write", "zone_temperature", zone_id=world.a.id)
    configure_channel(session, eink, "remote_sensors_state", "write", "fixed", fixed_text="disable")
    recorder = Recorder()
    await _send_controller_channels(session, recorder, PublicationState(), "zigbee2mqtt", JETZT)
    sent = {k: v for _, payload, _ in recorder.messages for k, v in payload.items()}
    assert sent == {"remote_temperature": 20.5, "remote_sensors_state": "disable"}


@pytest.mark.anyio
@pytest.mark.parametrize("switch", ["fehlt", "ohne enable"])
async def test_no_display_switch_is_sent_where_the_device_cannot_take_enable(
    session: Session, world: World, switch: str
) -> None:
    from thermoctl.db.models.device import DevicePropertyValue
    from thermoctl.domain.wall_controller_channels import configure_channel

    eink = _snzb(session)
    prop = session.scalar(select(DeviceProperty).where(
        DeviceProperty.device_id == eink.id, DeviceProperty.name == "remote_sensors_state"))
    assert prop is not None
    if switch == "fehlt":
        session.delete(prop)
    else:
        session.add_all([DevicePropertyValue(property_id=prop.id, value=v, sort_order=i)
                         for i, v in enumerate(("on", "off"))])
    session.flush()
    _assign(session, world.a, eink, "controller")
    create_zone_state(session, world.a).temperature_c = Decimal("20.5")
    session.flush()
    configure_channel(session, eink, "remote_temperature", "write", "zone_temperature", zone_id=world.a.id)
    recorder = Recorder()
    await _send_controller_channels(session, recorder, PublicationState(), "zigbee2mqtt", JETZT)
    assert [payload for _, payload, _ in recorder.messages] == [{"remote_temperature": 20.5}]


# ---- Schlafendes Batteriegerät -------------------------------------------------------------------


def _report(session: Session, device: Device, payload: dict[str, object], at: datetime) -> None:
    process_message(
        session, f"zigbee2mqtt/{device.external_id}", json.dumps(payload).encode(),
        base="zigbee2mqtt", received_at=at,
    )
    session.flush()


@pytest.mark.anyio
async def test_a_sleeping_display_gets_the_value_again_when_it_reports_until_it_echoes_it(
    session: Session, world: World
) -> None:
    eink = _snzb(session)
    _assign(session, world.a, eink, "controller")
    from thermoctl.domain.wall_controller_channels import configure_channel

    configure_channel(session, eink, "remote_temperature", "write", "sensor_temperature", source_device_id=world.sensor.id)
    _reading(session, world.sensor, "21.4", JETZT - timedelta(minutes=5))
    state, recorder = PublicationState(), Recorder()

    # Regeltakt: gesendet, aber das Gerät schlief -- Zigbee2MQTT bestätigt nichts.
    await _send_controller_channels(session, recorder, state, "zigbee2mqtt", JETZT)
    assert len(recorder.messages) == 1

    # Das Gerät meldet sich (wach): der Wert geht sofort noch einmal hinaus.
    _report(session, eink, {"temperature": 19.8, "humidity": 48, "battery": 100}, JETZT + timedelta(minutes=10))
    assert await send_display_values_on_report(session, recorder, state, "zigbee2mqtt", eink.id, JETZT + timedelta(minutes=10)) == 1
    assert recorder.messages[-1] == (
        "zigbee2mqtt/eink-bad/set", {"remote_temperature": 21.4, "remote_sensors_state": "enable"}, False
    )

    # Eine zweite Meldung gleich danach: kein Stau, kein Nachschieben im Sekundentakt.
    _report(session, eink, {"temperature": 19.8, "humidity": 48}, JETZT + timedelta(minutes=10, seconds=20))
    assert await send_display_values_on_report(session, recorder, state, "zigbee2mqtt", eink.id, JETZT + timedelta(minutes=10, seconds=20)) == 0

    # Zigbee2MQTT meldet den gesetzten Wert zurück (Echo): angekommen, nichts mehr zu tun.
    _report(session, eink, {"temperature": 19.8, "remote_temperature": 21.4}, JETZT + timedelta(minutes=12))
    assert await send_display_values_on_report(session, recorder, state, "zigbee2mqtt", eink.id, JETZT + timedelta(minutes=30)) == 0
    assert len(recorder.messages) == 2

    # Ein Anzeigewert ist kein Schaltbefehl: kein Eintrag im Befehlsprotokoll, also auch kein Fehlerstau.
    assert session.scalar(select(func.count()).select_from(DeviceCommand)) == 0


@pytest.mark.anyio
async def test_the_report_resend_publishes_on_the_service_loop_from_the_database_worker(
    session: Session, world: World
) -> None:
    from thermoctl.db.background import database_worker, run_database
    from thermoctl.domain.wall_controller_channels import configure_channel

    service = asyncio.get_running_loop()
    loops: list[bool] = []

    class LoopRecorder(Recorder):
        async def publishing(self, topic: str, payload: str, *, switches: bool, retained: bool = False) -> bool:
            loops.append(asyncio.get_running_loop() is service)
            return await super().publishing(topic, payload, switches=switches, retained=retained)

    eink = _snzb(session)
    _assign(session, world.a, eink, "controller")
    configure_channel(session, eink, "remote_temperature", "write", "sensor_temperature", source_device_id=world.sensor.id)
    _reading(session, world.sensor, "21.4", JETZT - timedelta(minutes=5))

    async with database_worker():
        assert await run_database(lambda: send_display_values_on_report(
            session, LoopRecorder(), PublicationState(), "zigbee2mqtt", eink.id, JETZT
        )) == 1

    assert loops == [True]


class FailingRecorder(Recorder):
    async def publishing(self, topic: str, payload: str, *, switches: bool, retained: bool = False) -> bool:
        await super().publishing(topic, payload, switches=switches, retained=retained)
        return False


@pytest.mark.anyio
async def test_the_report_resend_carries_only_display_values_and_retries_after_a_failed_send(
    session: Session, world: World
) -> None:
    from thermoctl.domain.wall_controller_channels import configure_channel

    eink = _snzb(session)
    _assign(session, world.a, eink, "controller")
    configure_channel(session, eink, "remote_temperature", "write", "sensor_temperature", source_device_id=world.sensor.id)
    # Ein gewöhnlicher Schreibkanal desselben Geräts: den schickt nur der Regeltakt, nie beim Melden
    # (ein Wandregler, an dem jemand dreht, würde sonst bei jeder Meldung zurückgesetzt).
    configure_channel(session, eink, "comfort_temperature_min", "write", "fixed", fixed_number=Decimal("18"))
    _reading(session, world.sensor, "21.4", JETZT - timedelta(minutes=5))
    state, failing = PublicationState(), FailingRecorder()

    assert await send_display_values_on_report(session, failing, state, "zigbee2mqtt", eink.id, JETZT) == 0
    assert failing.messages == [
        ("zigbee2mqtt/eink-bad/set", {"remote_temperature": 21.4, "remote_sensors_state": "enable"}, False)
    ]
    # Fehlgeschlagen: keine Sperre, die nächste Meldung versucht es sofort wieder.
    recorder = Recorder()
    assert await send_display_values_on_report(session, recorder, state, "zigbee2mqtt", eink.id, JETZT + timedelta(seconds=5)) == 1
    assert recorder.messages[0][1] == {"remote_temperature": 21.4, "remote_sensors_state": "enable"}


@pytest.mark.anyio
async def test_an_echo_rounded_by_the_device_counts_as_arrived(session: Session, world: World) -> None:
    from thermoctl.domain.wall_controller_channels import configure_channel

    eink = _snzb(session)
    _assign(session, world.a, eink, "controller")
    configure_channel(session, eink, "remote_temperature", "write", "sensor_temperature", source_device_id=world.sensor.id)
    _reading(session, world.sensor, "21.35", JETZT - timedelta(minutes=5))
    # Zigbee2MQTT schickt immer den ganzen Zustand, also auch den eigenen Messwert.
    _report(session, eink, {"temperature": 19.8, "remote_temperature": 21.4}, JETZT - timedelta(minutes=1))
    recorder = Recorder()
    assert await send_display_values_on_report(session, recorder, PublicationState(), "zigbee2mqtt", eink.id, JETZT) == 0
    assert recorder.messages == []


@pytest.mark.anyio
async def test_a_report_from_a_device_without_display_channels_sends_nothing(
    session: Session, world: World
) -> None:
    recorder = Recorder()
    assert await send_display_values_on_report(session, recorder, PublicationState(), "zigbee2mqtt", world.sensor.id, JETZT) == 0
    assert recorder.messages == []


@pytest.mark.anyio
async def test_a_display_that_became_an_actuator_gets_nothing_when_it_reports(
    session: Session, world: World
) -> None:
    """Auch ohne Raumbezug (Hotfix 3) bleibt die Sperre: Ist das Display inzwischen irgendwo Aktor,
    geht beim Melden nichts hinaus, obwohl der Kanal noch steht."""
    from thermoctl.domain.wall_controller_channels import configure_channel

    eink = _snzb(session)
    configure_channel(session, eink, "remote_temperature", "write", "sensor_temperature", source_device_id=world.sensor.id)
    _reading(session, world.sensor, "21.4", JETZT - timedelta(minutes=5))
    _assign(session, world.b, eink, "actuator")
    _report(session, eink, {"temperature": 19.8}, JETZT)
    recorder = Recorder()
    assert await send_display_values_on_report(session, recorder, PublicationState(), "zigbee2mqtt", eink.id, JETZT) == 0
    assert recorder.messages == []


@pytest.mark.anyio
async def test_a_display_that_is_an_actuator_somewhere_gets_nothing_when_it_reports(
    session: Session, world: World
) -> None:
    """Ohne Raum geht der Wert hinaus (Hotfix 3), auf einen Aktor nie -- auch nicht beim Nachsenden."""
    from thermoctl.domain.wall_controller_channels import configure_channel

    eink = _snzb(session)
    configure_channel(session, eink, "remote_temperature", "write", "sensor_temperature", source_device_id=world.sensor.id)
    _reading(session, world.sensor, "21.4", JETZT - timedelta(minutes=1))
    _assign(session, world.b, eink, "actuator")
    recorder = Recorder()
    assert await send_display_values_on_report(session, recorder, PublicationState(), "zigbee2mqtt", eink.id, JETZT) == 0
    assert recorder.messages == []


@pytest.mark.anyio
async def test_the_mqtt_handler_sends_the_display_value_when_the_sleeping_device_reports(
    session: Session, world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Durch den echten Nachrichten-Handler: Meldung des Geräts -> Anzeigewert geht hinaus."""
    from types import SimpleNamespace

    from thermoctl.app import _process_mqtt_message
    from thermoctl.config import get_settings
    from thermoctl.domain.wall_controller_channels import configure_channel

    eink = _snzb(session)
    _assign(session, world.a, eink, "controller")
    configure_channel(session, eink, "remote_temperature", "write", "sensor_temperature", source_device_id=world.sensor.id)
    from thermoctl.db.base import utcnow

    # Der Handler stempelt mit der echten Uhr; der Messwert muss davor liegen.
    _reading(session, world.sensor, "22.1", utcnow() - timedelta(minutes=5))
    recorder = Recorder()
    app = SimpleNamespace(state=SimpleNamespace(
        session_factory=lambda: Session(session.connection(), join_transaction_mode="create_savepoint"),
        publisher=recorder,
        publication_state=PublicationState(),
    ))
    settings = get_settings()
    base = settings.mqtt_base_topic

    await _process_mqtt_message(app, settings, f"{base}/eink-bad", b'{"temperature":19.6,"battery":100}')  # type: ignore[arg-type]
    assert recorder.messages == [
        (f"{base}/eink-bad/set", {"remote_temperature": 22.1, "remote_sensors_state": "enable"}, False)
    ]
    # Ein Fühler ohne Anzeige meldet sich: nichts zu senden.
    await _process_mqtt_message(app, settings, f"{base}/fuehler-a", b'{"temperature":22.1}')  # type: ignore[arg-type]
    # Eine Instanz, die nicht führt, sendet nicht (wie im Regeltakt), auch wenn das Gerät wach ist.
    from thermoctl.services import cluster

    monkeypatch.setattr(cluster, "is_leader", lambda *_a, **_k: False)
    await _process_mqtt_message(app, settings, f"{base}/eink-bad", b'{"temperature":19.6,"battery":99}')  # type: ignore[arg-type]
    assert len(recorder.messages) == 1


# ---- Runde 2, B1: Luftfeuchtigkeit als Anzeige, übrige Eingänge ehrlich gesperrt -----------------------

NOT_SAVED = "Verbindungen zwischen Geräten werden nicht gespeichert."


def _humidity(session: Session, device: Device, value: str, at: datetime) -> None:
    """Ein Feuchtemesswert (das Gerät braucht die Fähigkeit `humidity`, siehe `_with`)."""
    from tests.helpers import capability

    session.add(
        Measurement(
            device_id=device.id, capability_id=capability(session, "humidity").id,
            value_numeric=Decimal(value), measured_at=at, received_at=at,
        )
    )
    session.flush()


def _map(client: object) -> dict[str, object]:
    return _call(client, "GET", "/ui-api/devices/map").json()  # type: ignore[arg-type,no-any-return]


def _port(graph: dict[str, object], port_id: str) -> dict[str, object]:
    return next(p for n in graph["nodes"] for p in n["ports"] if p["id"] == port_id)  # type: ignore[attr-defined]


def test_a_sensor_humidity_feeds_the_humidity_display_and_is_stored_as_a_humidity_channel(
    client_als: Als, world: World, session: Session
) -> None:
    eink = _snzb(session)
    zone_mit_fuehler(session, world.a, eink)
    _with(session, world.sensor, "humidity")
    client = _manage(client_als, world.a)
    out_port = f"dev-{world.sensor.id}-humidity"
    in_port = property_port_id(eink.id, "remote_humidity")

    check = _call(client, "GET", "/ui-api/devices/map/check", params={"from_id": out_port, "to_id": in_port})
    assert check.json()["ok"] is True, check.json()
    response = _connect(client, out_port, in_port)
    assert response.status_code == 200, response.text  # type: ignore[attr-defined]
    assert _channels(session, eink) == [("remote_humidity", "write", "sensor_humidity", None, world.sensor.id)]
    assert _roles(session, eink) == {"controller"}
    lines = [c for c in _map(client)["connections"] if c["in_port"] == in_port]  # type: ignore[attr-defined]
    assert [(c["out_port"], c["editable"]) for c in lines] == [(out_port, True)]


@pytest.mark.anyio
async def test_the_humidity_display_value_is_sent_with_the_remote_display_switched_on(
    session: Session, world: World
) -> None:
    from thermoctl.domain.wall_controller_channels import configure_channel

    eink = _snzb(session)
    _assign(session, world.a, eink, "controller")
    _with(session, world.sensor, "humidity")
    configure_channel(session, eink, "remote_humidity", "write", "sensor_humidity", source_device_id=world.sensor.id)
    _humidity(session, world.sensor, "47.7", JETZT - timedelta(minutes=1))
    recorder = Recorder()
    await _send_controller_channels(session, recorder, PublicationState(), "zigbee2mqtt", JETZT)
    assert recorder.messages == [
        ("zigbee2mqtt/eink-bad/set", {"remote_humidity": 47.7, "remote_sensors_state": "enable"}, False)
    ]


def test_a_humidity_channel_needs_a_source_device(session: Session, world: World) -> None:
    from thermoctl.domain.wall_controller_channels import ControllerChannelError, configure_channel

    eink = _snzb(session)
    _assign(session, world.a, eink, "controller")
    with pytest.raises(ControllerChannelError, match="Quellgerät"):
        configure_channel(session, eink, "remote_humidity", "write", "sensor_humidity")
    # Eine Zone allein ist keine Quelle für Feuchte: sie wird verworfen, der Fühler bleibt.
    channel = configure_channel(session, eink, "remote_humidity", "write", "sensor_humidity",
                                zone_id=world.a.id, source_device_id=world.sensor.id)
    assert (channel.zone_id, channel.source_device_id) == (None, world.sensor.id)


@pytest.mark.anyio
async def test_a_sleeping_display_gets_the_humidity_again_until_it_echoes_it_within_half_a_percent(
    session: Session, world: World
) -> None:
    from thermoctl.domain.wall_controller_channels import configure_channel

    eink = _snzb(session)
    _assign(session, world.a, eink, "controller")
    _with(session, world.sensor, "humidity")
    configure_channel(session, eink, "remote_temperature", "write", "sensor_temperature", source_device_id=world.sensor.id)
    configure_channel(session, eink, "remote_humidity", "write", "sensor_humidity", source_device_id=world.sensor.id)
    _reading(session, world.sensor, "21.4", JETZT - timedelta(minutes=5))
    _humidity(session, world.sensor, "47.7", JETZT - timedelta(minutes=5))
    state, recorder = PublicationState(), Recorder()

    # Das Gerät meldet sich, ohne Echo: beide Anzeigewerte in einer Nachricht.
    _report(session, eink, {"temperature": 19.8, "humidity": 50}, JETZT)
    assert await send_display_values_on_report(session, recorder, state, "zigbee2mqtt", eink.id, JETZT) == 1
    assert recorder.messages[-1][1] == {"remote_humidity": 47.7, "remote_temperature": 21.4, "remote_sensors_state": "enable"}

    # Echo der Temperatur stimmt, die Feuchte kommt gerundet auf ganze Prozent zurück (48): angekommen.
    _report(session, eink, {"temperature": 19.8, "remote_temperature": 21.4, "remote_humidity": 48}, JETZT + timedelta(minutes=5))
    assert await send_display_values_on_report(session, recorder, state, "zigbee2mqtt", eink.id, JETZT + timedelta(minutes=5)) == 0

    # Die Quelle ändert sich um mehr als ein halbes Prozent: nur die Feuchte geht erneut hinaus.
    _humidity(session, world.sensor, "52.0", JETZT + timedelta(minutes=6))
    assert await send_display_values_on_report(session, recorder, state, "zigbee2mqtt", eink.id, JETZT + timedelta(minutes=10)) == 1
    assert recorder.messages[-1][1] == {"remote_humidity": 52.0, "remote_sensors_state": "enable"}


# Runde 3, B1 (Entscheidung 2CAA18F4): ein Text für Gerätekarte und Bediengeräte, wahr an beiden --
# ortsneutral, denn er steht auch auf „Bediengeräte“ selbst. Nur die Gerätekarte sagt dazu, wo.
CONFIG_FIELD = ("Einstellung des Geräts, kein Anzeigewert: Messwerte und Zonenwerte schickt thermoctl nur an die "
                "Anzeige-Eingänge. Dieses Feld nimmt nur einen festen Wert an.")
CONFIG_FIELD_IN_MAP = f"{CONFIG_FIELD} Einstellen lässt er sich auf der Seite „Bediengeräte“."
NOT_A_DISPLAY = CONFIG_FIELD
SWITCH_NOTE = ("Schickt thermoctl Anzeigewerte an dieses Gerät, geht hier „enable“ automatisch mit, solange "
               "kein eigener Wert gespeichert ist.")


def test_the_other_inputs_of_a_display_are_technical_and_honestly_blocked_before_and_after_docking(
    client_als: Als, world: World, session: Session
) -> None:
    eink = _snzb(session)
    session.add(DeviceProperty(device_id=eink.id, name="temperature_calibration", value_type="numeric",
                               unit="°C", is_readable=True, is_writable=True))
    session.flush()
    zone_mit_fuehler(session, world.a, eink)
    _with(session, world.sensor, "humidity")
    client = _manage(client_als, world.a)
    sensor_out = f"dev-{world.sensor.id}-temperature"

    for docked in (False, True):
        graph = _map(client)
        for name in ("comfort_temperature_min", "temperature_calibration"):
            port = _port(graph, property_port_id(eink.id, name))
            assert port["technical"] is True, (docked, name)
            assert port["blocked_reason"] == CONFIG_FIELD_IN_MAP, (docked, port)
            check = _call(client, "GET", "/ui-api/devices/map/check",
                          params={"from_id": sensor_out, "to_id": property_port_id(eink.id, name)}).json()
            assert check["ok"] is False and str(check["reason"]).startswith(NOT_A_DISPLAY), (docked, check)
            refused = _fehler(_connect(client, sensor_out, property_port_id(eink.id, name)), 422, "connection_rejected")
            assert refused["detail"].startswith(NOT_A_DISPLAY), (docked, refused)
        # Die Anzeige-Eingänge sind offen: keine Aktor-Sperre an einem Gerät, das nirgends Aktor ist.
        for name in ("remote_temperature", "remote_humidity"):
            port = _port(graph, property_port_id(eink.id, name))
            assert (port["technical"], port["blocked_reason"]) == (False, None), (docked, port)
        if not docked:
            assert _connect(client, sensor_out, property_port_id(eink.id, "remote_temperature")).status_code == 200  # type: ignore[attr-defined]
    assert [c[0] for c in _channels(session, eink)] == ["remote_temperature"]


def test_a_wall_controller_without_display_inputs_keeps_its_open_inputs(
    client_als: Als, world: World, session: Session
) -> None:
    # Gegenprobe: Der Drehknopf hat keinen Anzeige-Eingang; sein °C-Feld bleibt ein normaler Eingang.
    client = _manage(client_als, world.a)
    port = _port(_map(client), property_port_id(world.ctrl.id, "external_temperature"))
    assert (port["technical"], port["blocked_reason"]) == (False, None)


def test_the_actuator_notice_at_a_display_appears_only_where_it_is_an_actuator(
    client_als: Als, world: World, session: Session
) -> None:
    eink = _snzb(session)
    zone_mit_fuehler(session, world.a, eink)
    _assign(session, world.b, eink, "actuator")
    client = _manage(client_als, world.a)
    graph = _map(client)
    assert "nirgends Aktor" in str(_port(graph, property_port_id(eink.id, "remote_humidity"))["blocked_reason"])
    assert str(_port(graph, property_port_id(eink.id, "comfort_temperature_min"))["blocked_reason"]).startswith(NOT_A_DISPLAY)


def test_no_connection_to_a_display_ends_in_not_saved(
    client_als: Als, world: World, session: Session
) -> None:
    eink = _snzb(session)
    zone_mit_fuehler(session, world.a, eink)
    _with(session, world.sensor, "humidity")
    client = _manage(client_als, world.a)
    eink_inputs = [property_port_id(eink.id, n) for n in ("remote_temperature", "remote_humidity", "comfort_temperature_min")]
    for docked in (False, True):
        graph = _map(client)
        outputs = [p["id"] for n in graph["nodes"] for p in n["ports"] if p["direction"] == "out"]  # type: ignore[attr-defined]
        for out in outputs:
            for inp in eink_inputs:
                check = _call(client, "GET", "/ui-api/devices/map/check", params={"from_id": out, "to_id": inp}).json()
                if check["ok"]:
                    continue  # verbindbar: dann wird es auch gespeichert (oben geprüft)
                refused = _call(client, "POST", "/ui-api/devices/map/connect", {"from_id": out, "to_id": inp})
                assert refused.status_code in (404, 409, 422), (out, inp, refused.text)
                assert refused.json()["detail"] != NOT_SAVED, (docked, out, inp)
                assert check["reason"] != NOT_SAVED, (docked, out, inp)
        if not docked:
            assert _connect(client, f"dev-{world.sensor.id}-temperature", eink_inputs[0]).status_code == 200  # type: ignore[attr-defined]
            assert _connect(client, f"dev-{world.sensor.id}-humidity", eink_inputs[1]).status_code == 200  # type: ignore[attr-defined]


def test_humidity_into_the_temperature_display_is_refused_with_the_real_reason(
    client_als: Als, world: World, session: Session
) -> None:
    eink = _snzb(session)
    zone_mit_fuehler(session, world.a, eink)
    _with(session, world.sensor, "humidity")
    client = _manage(client_als, world.a)
    for out, inp, shows, delivers in (
        (f"dev-{world.sensor.id}-humidity", "remote_temperature", "Temperatur", "Luftfeuchtigkeit"),
        (f"dev-{world.sensor.id}-temperature", "remote_humidity", "Luftfeuchtigkeit", "Temperatur"),
        (zone_port_id(world.a.id, "room_temperature"), "remote_humidity", "Luftfeuchtigkeit", "Temperatur"),
    ):
        refused = _fehler(_connect(client, out, property_port_id(eink.id, inp)), 422, "connection_rejected")
        assert f"zeigt {shows}" in refused["detail"] and f"liefert {delivers}" in refused["detail"], refused
    assert _channels(session, eink) == []


def test_the_controllers_page_shows_and_saves_the_humidity_channel(
    client_als: Als, world: World, session: Session
) -> None:
    eink = _snzb(session)
    _assign(session, world.a, eink, "controller")
    _with(session, world.sensor, "humidity")
    client = _manage(client_als, world.a)
    saved = _call(client, "POST", "/ui-api/controllers/channel", {
        "device_id": eink.id, "property_name": "remote_humidity", "direction": "write",
        "kind": "sensor_humidity", "source_device_id": world.sensor.id,
    })
    assert saved.status_code == 200, saved.text
    body = saved.json()
    kinds = {k["code"]: k["label"] for k in body["kinds"]}
    assert kinds["sensor_humidity"] == "Luftfeuchtigkeit eines Geräts"
    shown = next(d for d in body["controllers"] if d["id"] == eink.id)
    channel = next(c for c in shown["channels"] if c["property_name"] == "remote_humidity")
    assert (channel["kind"], channel["source_device_id"]) == ("sensor_humidity", world.sensor.id)
    missing = _fehler(_call(client, "POST", "/ui-api/controllers/channel", {
        "device_id": eink.id, "property_name": "remote_humidity", "direction": "write", "kind": "sensor_humidity",
    }), 422, "channel_invalid")
    assert "Quellgerät" in missing["detail"]


@pytest.mark.migration
def test_the_humidity_channel_kind_migration_adds_only_and_goes_back(migrations_database_url: str) -> None:
    """`b7e2d4a1c9f3`: ergänzt die Kanalart in einer bestehenden Anlage, genau einmal; zurück ohne Rest."""
    from sqlalchemy import create_engine, text

    from tests.test_migrations import _alembic

    assert _alembic(migrations_database_url, "downgrade", "base").returncode == 0
    up = _alembic(migrations_database_url, "upgrade", "a3e5c7d9f1b2")
    assert up.returncode == 0, up.stderr
    engine = create_engine(migrations_database_url)
    try:
        count = "SELECT COUNT(*) FROM channel_kind WHERE code = 'sensor_humidity'"
        with engine.begin() as db:
            # Eine Anlage von vor dieser Freigabe: die Art fehlt (`e4b8a21c7f10` las damals eine kürzere Liste).
            db.execute(text("DELETE FROM channel_kind WHERE code = 'sensor_humidity'"))
        head = _alembic(migrations_database_url, "upgrade", "head")
        assert head.returncode == 0, head.stderr
        with engine.begin() as db:
            assert db.execute(text(count)).scalar() == 1
            assert db.execute(text("SELECT label FROM channel_kind WHERE code = 'sensor_humidity'")).scalar() == "Luftfeuchtigkeit eines Geräts"
            db.execute(text("INSERT INTO device (external_id, display_name, integration_id, is_enabled, is_group, is_external_zigbee) "
                            "SELECT 'eink', 'eink', id, TRUE, FALSE, FALSE FROM integration WHERE code = 'zigbee2mqtt'"))
            db.execute(text("INSERT INTO controller_channel (device_id, property_name, direction, kind_id) "
                            "SELECT d.id, 'remote_humidity', 'write', k.id FROM device d, channel_kind k "
                            "WHERE d.external_id = 'eink' AND k.code = 'sensor_humidity'"))
        back = _alembic(migrations_database_url, "downgrade", "a3e5c7d9f1b2")
        assert back.returncode == 0, back.stderr
        with engine.begin() as db:
            assert db.execute(text(count)).scalar() == 0
            assert db.execute(text("SELECT COUNT(*) FROM controller_channel")).scalar() == 0
        again = _alembic(migrations_database_url, "upgrade", "head")
        assert again.returncode == 0, again.stderr
        with engine.begin() as db:
            assert db.execute(text(count)).scalar() == 1
    finally:
        engine.dispose()


# ---- Runde 2, B2: Beschriftungen in Alltagssprache, eine Quelle trägt einen Namen ------------------


def test_display_inputs_carry_everyday_labels_and_the_raw_name_only_in_the_tooltip(
    client_als: Als, world: World, session: Session
) -> None:
    eink = _snzb(session)
    zone_mit_fuehler(session, world.a, eink)
    graph = _map(_manage(client_als, world.a))
    for name, label in (("remote_temperature", "Anzeige: Temperatur"), ("remote_humidity", "Anzeige: Luftfeuchtigkeit")):
        port = _port(graph, property_port_id(eink.id, name))
        assert (port["label"], port["property_name"]) == (label, name)
        assert f"({name})" in str(port["tooltip"]), port["tooltip"]
    # Ein Wort für die Feuchte, überall gleich: auch im Tooltip und in den Hinweisen.
    humidity_port = _port(graph, property_port_id(eink.id, "remote_humidity"))
    assert "die Luftfeuchtigkeit eines Fühlers" in str(humidity_port["tooltip"]), humidity_port["tooltip"]
    assert "Luftfeuchte" not in json.dumps(graph, ensure_ascii=False)
    # Die übrigen Felder behalten ihren Rohnamen: sie erscheinen nur hinter „technische Werte zeigen“.
    assert _port(graph, property_port_id(eink.id, "comfort_temperature_min"))["label"] == "comfort_temperature_min"


def test_the_success_message_and_the_connection_row_name_the_source_alike(
    client_als: Als, world: World, session: Session
) -> None:
    eink = _snzb(session)
    zone_mit_fuehler(session, world.a, eink)
    _with(session, world.sensor, "humidity")
    client = _manage(client_als, world.a)
    graph = _map(client)
    for capability_code, name, display in (
        ("temperature", "remote_temperature", "Anzeige: Temperatur"),
        ("humidity", "remote_humidity", "Anzeige: Luftfeuchtigkeit"),
    ):
        out_port = f"dev-{world.sensor.id}-{capability_code}"
        word = _port(graph, out_port)["label"]  # so heißt der Ausgang in Liste und Karte
        title = f"fuehler-a: {word} → eink-bad ({display})"
        response = _connect(client, out_port, property_port_id(eink.id, name))
        assert response.status_code == 200, response.text  # type: ignore[attr-defined]
        assert response.json()["message"].startswith(f"Verbunden: {title}."), response.json()  # type: ignore[attr-defined]
        row = next(c for c in _map(client)["connections"] if c["in_port"] == property_port_id(eink.id, name))  # type: ignore[attr-defined]
        assert (row["title"], row["property_name"]) == (title, name)
    # Eine Zone als Quelle: dasselbe Muster, das Wort ist der Name des Zonen-Ausgangs.
    _call(client, "POST", "/ui-api/devices/map/disconnect", {"connection_id": row["id"]})
    eink2 = _snzb(session, "eink-flur")
    zone_mit_fuehler(session, world.a, eink2)
    response = _connect(client, zone_port_id(world.a.id, "room_temperature"), property_port_id(eink2.id, "remote_temperature"))
    assert response.json()["message"].startswith("Verbunden: Wohnen: Raumtemperatur → eink-flur (Anzeige: Temperatur).")  # type: ignore[attr-defined]
    gone = _call(client, "POST", "/ui-api/devices/map/disconnect", {"connection_id": next(
        c["id"] for c in _map(client)["connections"] if c["in_port"] == property_port_id(eink2.id, "remote_temperature")  # type: ignore[attr-defined]
    )})
    assert gone.json()["message"].startswith("Verbindung gelöst: Wohnen: Raumtemperatur → eink-flur (Anzeige: Temperatur).")


# ---- Runde 2, B3: Stand je Anzeige-Linie (angekommen oder nicht) ----------------------------------


def _line(client: object, in_port: str) -> dict[str, object]:
    return next(c for c in _map(client)["connections"] if c["in_port"] == in_port)  # type: ignore[attr-defined]


def _echo(session: Session, device: Device, name: str, value: str, at: datetime) -> None:
    prop = session.scalar(select(DeviceProperty).where(DeviceProperty.device_id == device.id, DeviceProperty.name == name))
    assert prop is not None
    prop.last_value_number, prop.last_value_at = Decimal(value), at
    session.flush()


def test_each_display_line_tells_whether_the_value_arrived(
    client_als: Als, world: World, session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    import thermoctl.web.ui_api_devices as devices

    # Feste Uhr (16:30 UTC, 17:30 in Berlin): Mit der echten Uhr fiel die Rückmeldung von vor
    # einer Minute kurz nach Mitternacht auf den Vortag und trug dann ein Datum.
    monkeypatch.setattr(devices, "utcnow", lambda: JETZT)
    eink = _snzb(session)
    zone_mit_fuehler(session, world.a, eink)
    _with(session, world.sensor, "humidity")
    client = _manage(client_als, world.a)
    temp_in, hum_in = (property_port_id(eink.id, n) for n in ("remote_temperature", "remote_humidity"))
    _connect(client, f"dev-{world.sensor.id}-temperature", temp_in)
    _connect(client, f"dev-{world.sensor.id}-humidity", hum_in)

    # 1. Die Quelle hat noch nichts gemessen.
    assert _line(client, temp_in)["display_status"] == {"state": "no_value", "text": "Noch kein Wert der Quelle."}

    # 2. Gemessen und gesendet, das schlafende Gerät hat es nicht zurückgemeldet (auch kein falsches Echo).
    now = JETZT
    _reading(session, world.sensor, "21.4", now - timedelta(minutes=3))
    _humidity(session, world.sensor, "47.7", now - timedelta(minutes=3))
    _echo(session, eink, "remote_temperature", "20.0", now - timedelta(minutes=20))
    pending = _line(client, temp_in)["display_status"]
    assert pending == {
        "state": "pending",
        "text": "Gesendet: 21,4 °C, vom Gerät noch nicht bestätigt – ein Batteriegerät übernimmt den Wert, "
                "wenn es sich das nächste Mal meldet.",
    }
    assert _line(client, hum_in)["display_status"]["text"].startswith("Gesendet: 48 %, ")  # type: ignore[index]

    # 3. Das Echo stimmt mit dem aktuellen Quellwert überein (dieselbe Prüfung wie beim Nachsenden).
    echo_at = now - timedelta(minutes=1)
    _echo(session, eink, "remote_temperature", "21.4", echo_at)
    _echo(session, eink, "remote_humidity", "48", echo_at)
    assert _line(client, temp_in)["display_status"] == {"state": "shown", "text": "Angezeigt: 21,4 °C (Rückmeldung 17:29)"}
    assert _line(client, hum_in)["display_status"] == {"state": "shown", "text": "Angezeigt: 48 % (Rückmeldung 17:29)"}

    # Linien ohne Anzeige tragen keinen Stand.
    others = [c for c in _map(client)["connections"] if c["slot"] != "display"]  # type: ignore[attr-defined]
    assert others and all(c["display_status"] is None for c in others)


def test_an_older_echo_names_its_day(session: Session, world: World) -> None:
    from thermoctl.domain.wall_controller_channels import configure_channel, display_state

    eink = _snzb(session)
    _assign(session, world.a, eink, "controller")
    channel = configure_channel(session, eink, "remote_temperature", "write", "sensor_temperature", source_device_id=world.sensor.id)
    _reading(session, world.sensor, "21.4", JETZT - timedelta(days=2))
    _echo(session, eink, "remote_temperature", "21.4", datetime(2026, 12, 2, 7, 5))
    kind = session.get(ChannelKind, channel.kind_id)
    assert kind is not None
    assert display_state(session, channel, kind, JETZT, "Europe/Berlin").text == "Angezeigt: 21,4 °C (Rückmeldung 02.12. 08:05)"


def test_a_display_at_an_external_zigbee2mqtt_says_nothing_was_sent(session: Session, world: World) -> None:
    # Ein externes Zigbee2MQTT nimmt von thermoctl nur Schaltbefehle an (`MqttClient.publishing`):
    # „Gesendet“ wäre dort falsch.
    from thermoctl.domain.wall_controller_channels import configure_channel, display_state

    eink = _snzb(session)
    eink.is_external_zigbee = True
    _assign(session, world.a, eink, "controller")
    channel = configure_channel(session, eink, "remote_temperature", "write", "sensor_temperature", source_device_id=world.sensor.id)
    _reading(session, world.sensor, "21.4", JETZT - timedelta(minutes=1))
    kind = session.get(ChannelKind, channel.kind_id)
    assert kind is not None
    state = display_state(session, channel, kind, JETZT, None)
    assert state.state == "not_sent" and state.text.startswith("Nicht gesendet: "), state


# ---- Nachbesserung S1: Wertart der Quelle muss zur Einheit des Felds passen (Grundsatz 7) ---------

WRONG_UNIT = {
    ("sensor_humidity", "°C"): "Das passt nicht zusammen: Die Quelle liefert eine Luftfeuchtigkeit in %, "
                               "dieses Feld erwartet aber einen Wert in °C.",
    ("sensor_temperature", "%"): "Das passt nicht zusammen: Die Quelle liefert eine Temperatur in °C, "
                                 "dieses Feld erwartet aber einen Wert in %.",
}


def test_a_sensor_channel_is_refused_where_the_field_expects_another_unit(session: Session, world: World) -> None:
    from thermoctl.domain.wall_controller_channels import ControllerChannelError, configure_channel

    eink = _snzb(session)
    _assign(session, world.a, eink, "controller")
    _with(session, world.sensor, "humidity")
    for prop, kind, unit in (
        ("remote_temperature", "sensor_humidity", "°C"),
        ("comfort_temperature_min", "sensor_humidity", "°C"),
        ("remote_humidity", "sensor_temperature", "%"),
    ):
        with pytest.raises(ControllerChannelError) as refused:
            configure_channel(session, eink, prop, "write", kind, source_device_id=world.sensor.id)
        assert str(refused.value) == WRONG_UNIT[(kind, unit)], prop
    assert _channels(session, eink) == []
    # Passende Einheit geht weiterhin; ein Feld ohne Einheit nimmt keinen Fühlerwert (Karte
    # 1EBA8B21). Eine Luftfeuchtigkeit geht nur an die Feuchte-Anzeige (Nachbesserung S1b).
    session.add(DeviceProperty(device_id=eink.id, name="display_value", value_type="numeric",
                               is_readable=True, is_writable=True))
    session.flush()
    # Runde 3: An einem Anzeigegerät ist ein solches Feld eine Einstellung -- kein Messwert dorthin.
    for kind in ("sensor_humidity", "sensor_temperature"):
        with pytest.raises(ControllerChannelError) as config_field:
            configure_channel(session, eink, "display_value", "write", kind, source_device_id=world.sensor.id)
        assert str(config_field.value) == CONFIG_FIELD, kind
    configure_channel(session, eink, "remote_temperature", "write", "sensor_temperature", source_device_id=world.sensor.id)
    configure_channel(session, eink, "remote_humidity", "write", "sensor_humidity", source_device_id=world.sensor.id)
    assert [(c[0], c[2]) for c in _channels(session, eink)] == [
        ("remote_humidity", "sensor_humidity"),
        ("remote_temperature", "sensor_temperature"),
    ]


def test_changing_a_channel_to_the_wrong_unit_is_refused_and_an_old_mismatch_stays_untouched(
    session: Session, world: World
) -> None:
    from thermoctl.domain.wall_controller_channels import ControllerChannelError, configure_channel

    eink = _snzb(session)
    _assign(session, world.a, eink, "controller")
    _with(session, world.sensor, "humidity")
    configure_channel(session, eink, "remote_temperature", "write", "sensor_temperature", source_device_id=world.sensor.id)
    with pytest.raises(ControllerChannelError, match="passt nicht zusammen"):
        configure_channel(session, eink, "remote_temperature", "write", "sensor_humidity", source_device_id=world.sensor.id)
    # Ein schon gespeicherter Fehlgriff (aus der Zeit vor der Prüfung) wird nicht still entfernt.
    humidity_kind = session.scalar(select(ChannelKind).where(ChannelKind.code == "sensor_humidity"))
    assert humidity_kind is not None
    session.add(ControllerChannel(device_id=eink.id, property_name="comfort_temperature_min", direction="write",
                                  kind_id=humidity_kind.id, source_device_id=world.sensor.id))
    session.flush()
    assert _channels(session, eink) == [
        ("comfort_temperature_min", "write", "sensor_humidity", None, world.sensor.id),
        ("remote_temperature", "write", "sensor_temperature", None, world.sensor.id),
    ]


def test_the_controllers_page_refuses_humidity_on_a_temperature_field_with_the_real_reason(
    client_als: Als, world: World, session: Session
) -> None:
    eink = _snzb(session)
    _assign(session, world.a, eink, "controller")
    _with(session, world.sensor, "humidity")
    client = _manage(client_als, world.a)
    for prop, kind, unit in (
        ("remote_temperature", "sensor_humidity", "°C"),
        ("remote_humidity", "sensor_temperature", "%"),
    ):
        refused = _fehler(_call(client, "POST", "/ui-api/controllers/channel", {
            "device_id": eink.id, "property_name": prop, "direction": "write",
            "kind": kind, "source_device_id": world.sensor.id,
        }), 422, "channel_invalid")
        assert refused["detail"] == WRONG_UNIT[(kind, unit)], refused
    assert _channels(session, eink) == []


# ---- Nachbesserung S2: „Gesendet“ nur, wo das Senden den Wert nicht verwirft -----------------------

# Runde 3, B4: „Nicht gesendet“ nennt die Stelle und den Ausweg; eine Zone, die der Betrachter nicht
# sehen darf, nicht beim Namen.
NOT_SENT_ACTUATOR = ("Nicht gesendet: eink-bad ist in einer anderen Zone als Aktor eingetragen – auf einen Aktor "
                     "schreibt thermoctl keine Anzeigewerte. Ausweg: Die Rolle Aktor in der "
                     "anderen Zone entfernt, wer dort Geräte verwalten darf; danach geht der Wert beim nächsten "
                     "Melden des Geräts hinaus.")
NOT_SENT_ACTUATOR_IN_BAD = ("Nicht gesendet: eink-bad ist in Zone „Bad“ als Aktor eingetragen – auf einen Aktor "
                            "schreibt thermoctl keine Anzeigewerte. Ausweg: Unter „Geräte & Zuordnung“ bei "
                            "„eink-bad“ die Rolle Aktor in Zone „Bad“ entfernen; danach geht der Wert beim nächsten Melden des "
                            "Geräts hinaus.")
NOT_SENT_NO_CONTROLLER = ("Nicht gesendet: Das Gerät ist kein Bediengerät mehr – thermoctl schreibt nur "
                          "Bediengeräten Anzeigewerte.")


def test_a_display_that_became_an_actuator_says_not_sent_in_the_map(
    client_als: Als, world: World, session: Session
) -> None:
    # Der Versand fragt `may_be_written` vor jedem Senden erneut und verwirft den Wert;
    # die Karte darf dann nicht „Gesendet“ behaupten.
    eink = _snzb(session)
    zone_mit_fuehler(session, world.a, eink)
    client = _manage(client_als, world.a)
    temp_in = property_port_id(eink.id, "remote_temperature")
    assert _connect(client, zone_port_id(world.a.id, "room_temperature"), temp_in).status_code == 200  # type: ignore[attr-defined]
    create_zone_state(session, world.a).temperature_c = Decimal("21.4")
    session.flush()
    assert _line(client, temp_in)["display_status"]["state"] == "pending"  # type: ignore[index]
    _assign(session, world.b, eink, "actuator")  # später an anderer Stelle als Aktor eingetragen
    # Der Betrachter verwaltet nur „Wohnen“: das Bad bleibt ungenannt.
    assert _line(client, temp_in)["display_status"] == {"state": "not_sent", "text": NOT_SENT_ACTUATOR}
    # Wer das Bad sieht, liest die Zone und genau die Linie, die er trennen muss.
    both = _manage(client_als, world.a, world.b)
    assert _line(both, temp_in)["display_status"] == {"state": "not_sent", "text": NOT_SENT_ACTUATOR_IN_BAD}
    titles = [c["title"] for c in _map(both)["connections"]]  # type: ignore[attr-defined]
    assert "Bad: Heizbefehl → eink-bad" in titles, titles


def test_a_display_that_lost_its_room_keeps_getting_the_value(
    client_als: Als, world: World, session: Session
) -> None:
    eink = _snzb(session)
    zone_mit_fuehler(session, world.a, eink)
    client = _manage(client_als, world.a)
    temp_in = property_port_id(eink.id, "remote_temperature")
    assert _connect(client, zone_port_id(world.a.id, "room_temperature"), temp_in).status_code == 200  # type: ignore[attr-defined]
    create_zone_state(session, world.a).temperature_c = Decimal("21.4")
    for row in session.scalars(select(ZoneDevice).where(ZoneDevice.device_id == eink.id)):
        session.delete(row)  # die Bediengeräte-Zuordnung ist weg, der Kanal blieb stehen
    session.flush()
    # Hotfix 3: Ob das Display in einem Raum hängt, ändert nichts am Versand -- es bewegt nichts.
    assert _line(client, temp_in)["display_status"]["state"] == "pending"  # type: ignore[index]


def test_a_line_from_the_zone_temperature_or_setpoint_tells_its_state(
    client_als: Als, world: World, session: Session
) -> None:
    from thermoctl.db.models.operations import Setting
    from thermoctl.db.models.zone import ZoneSetpoint

    shows_room, shows_target = _snzb(session, "eink-ist"), _snzb(session, "eink-soll")
    zone_mit_fuehler(session, world.a, shows_room)
    client = _manage(client_als, world.a)
    room_in = property_port_id(shows_room.id, "remote_temperature")
    target_in = property_port_id(shows_target.id, "remote_temperature")
    assert _connect(client, zone_port_id(world.a.id, "room_temperature"), room_in).status_code == 200  # type: ignore[attr-defined]
    assert _connect(client, zone_port_id(world.a.id, "setpoint"), target_in).status_code == 200  # type: ignore[attr-defined]

    # Noch keine Isttemperatur der Zone: nichts zu senden.
    assert _line(client, room_in)["display_status"] == {"state": "no_value", "text": "Noch kein Wert der Quelle."}
    # Der Sollwert gilt immer (ohne Plan der Frostschutz des Raums, hier 7,5 °C).
    settings = session.get(Setting, 1)
    assert settings is not None
    session.add(ZoneSetpoint(zone_id=world.a.id, setpoint_mode_id=settings.frost_protection_mode_id,
                                temperature_c=Decimal("7.5")))
    create_zone_state(session, world.a).temperature_c = Decimal("19.8")
    session.flush()
    assert _line(client, room_in)["display_status"]["text"].startswith("Gesendet: 19,8 °C, ")  # type: ignore[index]
    assert _line(client, target_in)["display_status"]["text"].startswith("Gesendet: 7,5 °C, ")  # type: ignore[index]

    _echo(session, shows_room, "remote_temperature", "19.8", JETZT)
    _echo(session, shows_target, "remote_temperature", "7.5", JETZT)
    assert _line(client, room_in)["display_status"]["state"] == "shown"  # type: ignore[index]
    assert _line(client, target_in)["display_status"]["text"].startswith("Angezeigt: 7,5 °C (Rückmeldung ")  # type: ignore[index]


def test_display_state_names_why_nothing_is_sent(session: Session, world: World) -> None:
    from thermoctl.domain.wall_controller_channels import configure_channel, display_state

    eink = _snzb(session)
    controller = _assign(session, world.a, eink, "controller")
    channel = configure_channel(session, eink, "remote_temperature", "write", "sensor_temperature", source_device_id=world.sensor.id)
    _reading(session, world.sensor, "21.4", JETZT - timedelta(minutes=1))
    kind = session.get(ChannelKind, channel.kind_id)
    assert kind is not None
    assert display_state(session, channel, kind, JETZT, None).state == "pending"
    session.delete(controller)
    session.flush()
    # Ohne Rolle bekommt ein Gerät, das nichts bewegt, den Wert weiter (Hotfix 3) ...
    assert display_state(session, channel, kind, JETZT, None).state == "pending"
    # ... eines, das etwas bewegen kann, nur als Bediengerät.
    _with(session, eink, "switch")
    assert display_state(session, channel, kind, JETZT, None).text == NOT_SENT_NO_CONTROLLER
    _assign(session, world.b, eink, "actuator")
    assert display_state(session, channel, kind, JETZT, None).text == NOT_SENT_ACTUATOR
    assert display_state(session, channel, kind, JETZT, None, visible_zone_ids={world.b.id}).text == NOT_SENT_ACTUATOR_IN_BAD
    # Aktor wiegt schwerer als ein externes Zigbee2MQTT: das ist der Grund, der bleibt.
    eink.is_external_zigbee = True
    session.flush()
    assert display_state(session, channel, kind, JETZT, None).text == NOT_SENT_ACTUATOR


def test_saving_a_write_field_without_a_chosen_source_creates_no_channel(
    client_als: Als, world: World, session: Session
) -> None:
    # Nachbesserung W2: Die Seite Bediengeräte belegt ein unbelegtes Feld mit „Nicht belegt“ vor;
    # kommt trotzdem eine leere Wahl an, legt der Server nichts an.
    eink = _snzb(session)
    _assign(session, world.a, eink, "controller")
    client = _manage(client_als, world.a)
    _fehler(_call(client, "POST", "/ui-api/controllers/channel", {
        "device_id": eink.id, "property_name": "comfort_temperature_min", "direction": "write", "kind": "",
    }), 422, "channel_invalid")
    assert _channels(session, eink) == []


def test_only_a_remote_field_with_its_own_unit_is_a_display_input() -> None:
    # Nachbesserung N3: Ohne bekannte Wertart darf „keine Wertart == keine Einheit“ nicht als
    # Treffer zählen -- sonst wäre jedes Feld ohne Einheit ein Anzeige-Eingang.
    # S1b: dieselbe Regel gilt für Karte und Bediengeräte, samt „Gerät bewegt nichts“.
    from thermoctl.domain.wall_controller_channels import display_input_kind

    assert display_input_kind("remote_temperature", "°C", ()) == "temperature"
    assert display_input_kind("remote_humidity", "%", ("temperature", "humidity")) == "humidity"
    assert display_input_kind("remote_temperature", "%", ()) is None
    assert display_input_kind("remote_humidity", None, ()) is None
    assert display_input_kind("backlight", None, ()) is None
    assert display_input_kind("backlight", "lqi", ()) is None
    assert display_input_kind("comfort_temperature_min", "°C", ()) is None
    for moving in ("switch", "thermostat", "setpoint", "valve_position"):
        assert display_input_kind("remote_humidity", "%", ("humidity", moving)) is None, moving


HUMIDITY_ONLY_TO_DISPLAY = "Luftfeuchtigkeit eines Geräts lässt sich nur an einen Anzeige-Eingang für die Luftfeuchtigkeit schicken."


def test_the_controllers_page_sends_a_humidity_only_to_a_humidity_display(
    client_als: Als, world: World, session: Session
) -> None:
    # Nachbesserung S1b (Grundsatz 7): Die Einheitenprüfung allein ließe `sensor_humidity` an jedes
    # beschreibbare %-Feld -- etwa die Ventilöffnung eines Thermostats, das nur als Bediengerät
    # eingetragen ist. 55 % Luftfeuchtigkeit würden das Ventil dann auf 55 % öffnen.
    valve = _with(session, create_device(session, "ventil-bad"), "thermostat", "valve_position")
    for name in ("valve_opening", "remote_humidity"):
        session.add(DeviceProperty(device_id=valve.id, name=name, value_type="numeric", unit="%",
                                   min_value=Decimal("0"), max_value=Decimal("100"),
                                   is_readable=True, is_writable=True))
    eink = _snzb(session)
    session.add(DeviceProperty(device_id=eink.id, name="display_brightness", value_type="numeric", unit="%",
                               is_readable=True, is_writable=True))
    session.flush()
    _assign(session, world.a, valve, "controller")
    _assign(session, world.a, eink, "controller")
    _with(session, world.sensor, "humidity")
    client = _manage(client_als, world.a)

    def humidity_to(device: Device, prop: str) -> object:
        return _call(client, "POST", "/ui-api/controllers/channel", {
            "device_id": device.id, "property_name": prop, "direction": "write",
            "kind": "sensor_humidity", "source_device_id": world.sensor.id,
        })

    # Ventilöffnung; ein `remote_humidity` an einem Gerät, das etwas bewegt; ein %-Feld, das keine Anzeige ist
    # (am Anzeigegerät seit Runde 3 eine Einstellung des Geräts, mit deren Grund).
    for device, prop, detail in (
        (valve, "valve_opening", HUMIDITY_ONLY_TO_DISPLAY),
        (valve, "remote_humidity", HUMIDITY_ONLY_TO_DISPLAY),
        (eink, "display_brightness", CONFIG_FIELD),
    ):
        refused = _fehler(humidity_to(device, prop), 422, "channel_invalid")
        assert refused["detail"] == detail, prop
    assert _channels(session, valve) == [] and _channels(session, eink) == []
    # Die Feuchte-Anzeige des E-Ink-Fühlers nimmt den Wert weiterhin.
    saved = humidity_to(eink, "remote_humidity")
    assert saved.status_code == 200, saved.text  # type: ignore[attr-defined]
    assert _channels(session, eink) == [("remote_humidity", "write", "sensor_humidity", None, world.sensor.id)]


# ---- Runde 3, B1: eine Regel für Gerätekarte und Bediengeräte (Entscheidung 2CAA18F4) -------------

# In der Reihenfolge der Auswahl (`offered_kinds`: Fühler, Raum, fester Wert).
DISPLAY_TEMPERATURE_KINDS = ["sensor_temperature", "zone_temperature", "zone_setpoint"]
PLAIN_KINDS = ["sensor_temperature", "zone_temperature", "zone_setpoint", "fixed"]


def _set(client: object, device: Device, prop: str, kind: str, **extra: object) -> object:
    return _call(client, "POST", "/ui-api/controllers/channel", {
        "device_id": device.id, "property_name": prop, "direction": "write", "kind": kind, **extra,
    })


def test_the_controllers_page_refuses_a_measured_or_zone_value_on_a_display_setting(
    client_als: Als, world: World, session: Session
) -> None:
    # Vorher nahm „Bediengeräte“ die Temperatur eines Fühlers an `comfort_temperature_min` an
    # (°C passt zu °C), während die Gerätekarte dasselbe Feld sperrte.
    eink = _snzb(session)
    _assign(session, world.a, eink, "controller")
    client = _manage(client_als, world.a)
    for kind, extra in (
        ("sensor_temperature", {"source_device_id": world.sensor.id}),
        ("zone_temperature", {"zone_id": world.a.id}),
        ("zone_setpoint", {"zone_id": world.a.id}),
    ):
        refused = _fehler(_set(client, eink, "comfort_temperature_min", kind, **extra), 422, "channel_invalid")
        assert refused["detail"] == CONFIG_FIELD, kind
    assert _channels(session, eink) == []


def test_a_fixed_value_on_a_display_setting_is_allowed(
    client_als: Als, world: World, session: Session
) -> None:
    eink = _snzb(session)
    _assign(session, world.a, eink, "controller")
    client = _manage(client_als, world.a)
    saved = _set(client, eink, "comfort_temperature_min", "fixed", fixed_number="18")
    assert saved.status_code == 200, saved.text  # type: ignore[attr-defined]
    assert _channels(session, eink) == [("comfort_temperature_min", "write", "fixed", None, None)]


FIXED_MISSING = "Der feste Wert fehlt. Trage ihn unter „Fester Text“ bzw. „Feste Zahl“ ein."


@pytest.mark.parametrize(
    ("prop", "extra"),
    [
        ("comfort_temperature_min", {}),  # Zahlfeld ohne Zahl
        ("comfort_temperature_min", {"fixed_text": "18"}),  # Zahlfeld: ein Text ersetzt die Zahl nicht
        ("remote_sensors_state", {}),  # Textfeld ohne Text
        ("remote_sensors_state", {"fixed_text": "   "}),  # Textfeld, nur Leerzeichen
        ("remote_sensors_state", {"fixed_number": "3"}),  # Textfeld: eine Zahl ersetzt den Text nicht
    ],
)
def test_the_controllers_page_refuses_a_fixed_value_without_the_value(
    client_als: Als, world: World, session: Session, prop: str, extra: dict[str, str]
) -> None:
    # Die Oberfläche sperrt „Speichern“ vorher (`fixedValueMissing`); die Sperre bleibt hier.
    eink = _snzb(session)
    _assign(session, world.a, eink, "controller")
    client = _manage(client_als, world.a)
    refused = _fehler(_set(client, eink, prop, "fixed", **extra), 422, "channel_invalid")
    assert refused["detail"] == FIXED_MISSING
    assert _channels(session, eink) == []


def test_a_fixed_number_of_zero_is_a_value(client_als: Als, world: World, session: Session) -> None:
    # „0“ ist kein leerer Wert -- weder hier noch in der Oberfläche (`fixedValueMissing`).
    eink = _snzb(session)
    _assign(session, world.a, eink, "controller")
    saved = _set(_manage(client_als, world.a), eink, "comfort_temperature_min", "fixed", fixed_number="0")
    assert saved.status_code == 200, saved.text  # type: ignore[attr-defined]
    assert _channels(session, eink) == [("comfort_temperature_min", "write", "fixed", None, None)]


def test_a_display_input_takes_only_the_values_of_its_kind(session: Session, world: World) -> None:
    from thermoctl.domain.wall_controller_channels import ControllerChannelError, configure_channel

    eink = _snzb(session)
    _assign(session, world.a, eink, "controller")
    temperature_only = ("An die Anzeige der Temperatur schickt thermoctl nur die Temperatur eines Fühlers oder "
                        "die Ist-Temperatur oder den Sollwert einer Zone.")
    humidity_only = "An die Anzeige der Luftfeuchtigkeit schickt thermoctl nur die Luftfeuchtigkeit eines Fühlers."
    for prop, kind, extra, detail in (
        ("remote_temperature", "fixed", {"fixed_number": Decimal("20")}, temperature_only),
        ("remote_humidity", "fixed", {"fixed_number": Decimal("50")}, humidity_only),
        ("remote_humidity", "zone_temperature", {"zone_id": world.a.id}, humidity_only),
    ):
        with pytest.raises(ControllerChannelError) as refused:
            configure_channel(session, eink, prop, "write", kind, **extra)  # type: ignore[arg-type]
        assert str(refused.value) == detail, (prop, kind)
    assert _channels(session, eink) == []
    for kind, extra in (
        ("sensor_temperature", {"source_device_id": world.sensor.id}),
        ("zone_temperature", {"zone_id": world.a.id}),
        ("zone_setpoint", {"zone_id": world.a.id}),
    ):
        configure_channel(session, eink, "remote_temperature", "write", kind, **extra)  # type: ignore[arg-type]
        assert _channels(session, eink)[0][2] == kind


def test_allowed_write_kinds_names_each_branch_of_the_rule(session: Session, world: World) -> None:
    from thermoctl.domain.wall_controller_channels import allowed_write_kinds, display_inputs

    eink = _snzb(session)
    assert display_inputs(session, eink) == {"remote_temperature": "temperature", "remote_humidity": "humidity"}
    assert allowed_write_kinds(session, eink, "remote_temperature") == (frozenset(DISPLAY_TEMPERATURE_KINDS), None)
    assert allowed_write_kinds(session, eink, "remote_humidity") == (frozenset({"sensor_humidity"}), None)
    for setting in ("comfort_temperature_min", "remote_sensors_state"):
        assert allowed_write_kinds(session, eink, setting) == (frozenset({"fixed"}), CONFIG_FIELD), setting
    # Gerät ohne Anzeige-Eingang (Drehknopf): wie ausgeliefert, ohne Luftfeuchtigkeit.
    assert display_inputs(session, world.ctrl) == {}
    assert allowed_write_kinds(session, world.ctrl, "external_temperature") == (frozenset(PLAIN_KINDS), None)


def test_a_wall_controller_without_display_inputs_takes_what_it_always_took(
    client_als: Als, world: World, session: Session
) -> None:
    client = _manage(client_als, world.a)
    for kind, extra in (
        ("sensor_temperature", {"source_device_id": world.sensor.id}),
        ("zone_temperature", {"zone_id": world.a.id}),
        ("zone_setpoint", {"zone_id": world.a.id}),
        ("fixed", {"fixed_number": "20"}),
    ):
        saved = _set(client, world.ctrl, "external_temperature", kind, **extra)
        assert saved.status_code == 200, (kind, saved.text)  # type: ignore[attr-defined]
        assert _channels(session, world.ctrl)[0][2] == kind


def test_a_stored_channel_outside_the_rule_stays_and_is_listed(
    client_als: Als, world: World, session: Session
) -> None:
    # Gespeicherte Kanäle aus der Zeit vor der Regel werden weder gelöscht noch umgeschrieben.
    eink = _snzb(session)
    _assign(session, world.a, eink, "controller")
    sensor_kind = session.scalar(select(ChannelKind).where(ChannelKind.code == "sensor_temperature"))
    assert sensor_kind is not None
    session.add(ControllerChannel(device_id=eink.id, property_name="comfort_temperature_min", direction="write",
                                  kind_id=sensor_kind.id, source_device_id=world.sensor.id))
    session.flush()
    client = _manage(client_als, world.a)
    body = _call(client, "GET", "/ui-api/controllers").json()
    shown = next(d for d in body["controllers"] if d["id"] == eink.id)
    channel = next(c for c in shown["channels"] if c["property_name"] == "comfort_temperature_min")
    assert (channel["kind"], channel["display_state"]) == ("sensor_temperature", None)
    assert _channels(session, eink) == [("comfort_temperature_min", "write", "sensor_temperature", None, world.sensor.id)]


# ---- Runde 3, B2: Bediengeräte mit denselben Wörtern und demselben Stand wie die Gerätekarte -------


def test_the_controllers_page_names_display_inputs_rules_ranges_and_state_like_the_map(
    client_als: Als, world: World, session: Session
) -> None:
    eink = _snzb(session)
    for name, low, high in (("temperature_calibration", "-10", "10"), ("hysteresis", "0.5000", "2.5000")):
        session.add(DeviceProperty(device_id=eink.id, name=name, value_type="numeric", unit="°C",
                                   min_value=Decimal(low), max_value=Decimal(high),
                                   is_readable=True, is_writable=True))
    zone_mit_fuehler(session, world.a, eink)
    client = _manage(client_als, world.a)
    temp_in = property_port_id(eink.id, "remote_temperature")
    assert _connect(client, zone_port_id(world.a.id, "room_temperature"), temp_in).status_code == 200  # type: ignore[attr-defined]
    create_zone_state(session, world.a).temperature_c = Decimal("21.4")
    _fixed = _set(client, world.ctrl, "external_temperature", "fixed", fixed_number="20")
    assert _fixed.status_code == 200, _fixed.text  # type: ignore[attr-defined]
    session.flush()

    body = _call(client, "GET", "/ui-api/controllers").json()
    shown = next(d for d in body["controllers"] if d["id"] == eink.id)
    props = {p["name"]: p for p in shown["properties"]}
    # Die alten Felder bleiben (das Frontend liest sie noch).
    assert {"name", "unit", "min_value", "max_value", "writable", "values"} <= set(props["remote_humidity"])
    assert props["remote_temperature"]["display_label"] == "Anzeige: Temperatur"
    assert props["remote_humidity"]["display_label"] == "Anzeige: Luftfeuchtigkeit"
    assert props["comfort_temperature_min"]["display_label"] is None
    # Feldtitel auf „Bediengeräte“: dieselben Wörter wie die Gerätekarte (Merge mit Karte 1EBA8B21).
    assert props["remote_temperature"]["label"] == "Anzeige: Temperatur"
    assert props["remote_humidity"]["label"] == "Anzeige: Luftfeuchtigkeit"
    # Runde 4 (B4): auch die übrigen Felder des E-Ink-Geräts mit Alltagsnamen statt Rohname.
    assert props["comfort_temperature_min"]["label"] == "Komfortbereich: untere Temperatur"
    assert props["temperature"]["label"] == "Temperatur"
    assert props["remote_sensors_state"]["label"] == "Fernwert anzeigen (ein/aus)"
    assert (props["remote_temperature"]["write_kinds"], props["remote_temperature"]["write_hint"]) == (DISPLAY_TEMPERATURE_KINDS, None)
    assert (props["remote_humidity"]["write_kinds"], props["remote_humidity"]["write_hint"]) == (["sensor_humidity"], None)
    assert (props["comfort_temperature_min"]["write_kinds"], props["comfort_temperature_min"]["write_hint"]) == (["fixed"], CONFIG_FIELD)
    # Nicht beschreibbar: keine Kanalart, kein Hinweis.
    assert (props["temperature"]["write_kinds"], props["temperature"]["write_hint"]) == ([], None)
    assert props["remote_humidity"]["range_text"] == "5 bis 95\u00a0%"
    assert props["temperature_calibration"]["range_text"] == "−10 bis 10\u00a0°C"
    assert props["hysteresis"]["range_text"] == "0,5 bis 2,5\u00a0°C"
    assert props["temperature"]["range_text"] is None
    # Derselbe Stand wie an der Linie der Gerätekarte.
    channel = next(c for c in shown["channels"] if c["property_name"] == "remote_temperature")
    assert channel["display_state"] == _line(client, temp_in)["display_status"]
    assert channel["display_state"]["state"] == "pending"
    assert channel["display_state"]["text"].startswith("Gesendet: 21,4 °C, ")

    # Drehknopf ohne Anzeige-Eingang: keine Anzeige-Beschriftung, kein Stand, Kanalarten wie ausgeliefert.
    knob = next(d for d in body["controllers"] if d["id"] == world.ctrl.id)
    knob_prop = next(p for p in knob["properties"] if p["name"] == "external_temperature")
    assert (knob_prop["display_label"], knob_prop["write_kinds"], knob_prop["write_hint"]) == (None, PLAIN_KINDS, None)
    assert knob_prop["range_text"] == "0 bis 35\u00a0°C"
    assert [c["display_state"] for c in knob["channels"]] == [None]


def test_the_controllers_page_shows_why_an_actuator_takes_nothing_and_hides_foreign_zones(
    client_als: Als, world: World, session: Session
) -> None:
    eink = _snzb(session)
    zone_mit_fuehler(session, world.a, eink)
    client = _manage(client_als, world.a)
    temp_in = property_port_id(eink.id, "remote_temperature")
    assert _connect(client, zone_port_id(world.a.id, "room_temperature"), temp_in).status_code == 200  # type: ignore[attr-defined]
    _assign(session, world.b, eink, "actuator")
    body = _call(client, "GET", "/ui-api/controllers").json()
    shown = next(d for d in body["controllers"] if d["id"] == eink.id)
    props = {p["name"]: p for p in shown["properties"]}
    for name in ("remote_temperature", "comfort_temperature_min"):
        assert props[name]["write_kinds"] == [], name
        # Derselbe Grund wie die Standzeile: Stelle (verdeckte Zone ohne Namen) und Ausweg.
        assert props[name]["write_hint"] == NOT_SENT_ACTUATOR, name
    channel = next(c for c in shown["channels"] if c["property_name"] == "remote_temperature")
    assert channel["display_state"] == {"state": "not_sent", "text": NOT_SENT_ACTUATOR}
    assert "Bad" not in channel["display_state"]["text"]


def test_not_sent_names_several_zones_and_hidden_ones_without_their_name() -> None:
    from thermoctl.domain.wall_controller_channels import not_sent_actuator_text

    assert not_sent_actuator_text("E-Ink", ["Bad", "Keller"], 1) == (
        "Nicht gesendet: E-Ink ist in den Zonen „Bad“ und „Keller“ und in einer anderen Zone als Aktor "
        "eingetragen – auf einen Aktor schreibt thermoctl keine Anzeigewerte. Ausweg: Unter „Geräte & Zuordnung“ "
        "bei „E-Ink“ die Rolle Aktor in den Zonen „Bad“ und „Keller“ entfernen; die Rolle Aktor "
        "in der anderen Zone entfernt, wer dort Geräte verwalten darf; danach geht der Wert beim nächsten "
        "Melden des Geräts hinaus."
    )
    assert "in anderen Zonen als Aktor" in not_sent_actuator_text("E-Ink", [], 2)
    assert "in den anderen Zonen entfernt" in not_sent_actuator_text("E-Ink", [], 2)


def test_range_text_reads_like_a_person_writes_it() -> None:
    from thermoctl.domain.number_text import range_text

    # Geschütztes Leerzeichen vor der Einheit: „°C“ und „%“ brechen nie allein in die nächste Zeile.
    assert range_text(Decimal("5.0000"), Decimal("95.0000"), "%") == "5 bis 95\u00a0%"
    assert range_text(Decimal("-10"), Decimal("10"), "°C") == "−10 bis 10\u00a0°C"
    assert range_text(Decimal("0.5000"), Decimal("2.5000"), "°C") == "0,5 bis 2,5\u00a0°C"
    assert range_text(Decimal("0"), Decimal("100"), None) == "0 bis 100"
    assert range_text(Decimal("-0.0"), None, "K") == "ab 0\u00a0K"
    assert range_text(None, Decimal("60"), "°C") == "bis 60\u00a0°C"
    assert range_text(None, None, "°C") is None


# ---- Runde 3, B6: Meldungen der Anzeige mit deutschen Anführungszeichen ----------------------------


def test_display_messages_quote_with_german_marks(client_als: Als, world: World, session: Session) -> None:
    from thermoctl.domain.mapping_map import VIA_ZONE_REASON

    eink = _snzb(session)
    zone_mit_fuehler(session, world.a, eink)
    _with(session, world.sensor, "humidity")
    client = _manage(client_als, world.a)
    refused = _fehler(_connect(client, f"dev-{world.sensor.id}-humidity", property_port_id(eink.id, "remote_temperature")),
                      422, "connection_rejected")
    assert refused["detail"].startswith("Passt nicht: „Anzeige: Temperatur“ von „eink-bad“ zeigt Temperatur, "), refused
    assert "'" not in refused["detail"]
    assert "„Raumtemperatur“" in VIA_ZONE_REASON and "'" not in VIA_ZONE_REASON


# ---- Runde 3, Nachbesserung nach dem Kreuzreview ---------------------------------------------------


def test_the_setting_hint_names_no_page_and_the_display_switch_says_what_goes_along(
    client_als: Als, world: World, session: Session
) -> None:
    eink = _snzb(session)
    zone_mit_fuehler(session, world.a, eink)
    _assign(session, world.a, eink, "controller")
    client = _manage(client_als, world.a)
    assert "Bediengeräte" not in CONFIG_FIELD
    body = _call(client, "GET", "/ui-api/controllers").json()
    props = {p["name"]: p for p in next(d for d in body["controllers"] if d["id"] == eink.id)["properties"]}
    assert props["comfort_temperature_min"]["write_hint"] == CONFIG_FIELD
    # `display_companions`: Ohne eigenen Kanal geht `enable` mit jedem Anzeigewert mit.
    assert props["remote_sensors_state"]["write_hint"] == f"{CONFIG_FIELD} {SWITCH_NOTE}"


def test_the_display_switch_note_appears_only_where_enable_can_go_along() -> None:
    from thermoctl.domain.wall_controller_channels import CONFIG_FIELD_REASON, config_field_hint

    assert config_field_hint("remote_sensors_state", ["enable", "disable"]) == f"{CONFIG_FIELD_REASON} {SWITCH_NOTE}"
    assert config_field_hint("remote_sensors_state", []) == f"{CONFIG_FIELD_REASON} {SWITCH_NOTE}"
    # Nimmt das Gerät kein `enable`, schickt `display_companions` nichts mit -- dann kein Satz dazu.
    assert config_field_hint("remote_sensors_state", ["date", "off"]) == CONFIG_FIELD_REASON
    assert config_field_hint("comfort_temperature_min", []) == CONFIG_FIELD_REASON


def test_the_controllers_page_shows_no_state_of_a_zone_the_viewer_may_not_read(
    client_als: Als, world: World, session: Session
) -> None:
    # Review R2: Der Stand („Gesendet: 19,0 °C …“) verriete den Wert einer fremden Zone. Die
    # Gerätekarte zeichnet eine solche Linie gar nicht (`_display_connections`), hier bleibt der Kanal
    # sichtbar, nur ohne Stand.
    from thermoctl.domain.wall_controller_channels import configure_channel

    eink = _snzb(session)
    zone_mit_fuehler(session, world.a, eink)
    _assign(session, world.a, eink, "controller")
    _assign(session, world.b, eink, "controller")
    create_zone_state(session, world.b).temperature_c = Decimal("19.0")
    configure_channel(session, eink, "remote_temperature", "write", "zone_temperature", zone_id=world.b.id)
    session.flush()
    states = {}
    # Nacheinander anmelden: `client_als` meldet denselben Client jeweils neu an.
    for who, zones in (("a", (world.a,)), ("a+b", (world.a, world.b))):
        client = _manage(client_als, *zones)
        body = _call(client, "GET", "/ui-api/controllers").json()
        device = next(d for d in body["controllers"] if d["id"] == eink.id)
        channel = next(c for c in device["channels"] if c["property_name"] == "remote_temperature")
        states[who] = channel["display_state"]
    assert states["a"] is None
    assert states["a+b"] is not None and "19,0" in states["a+b"]["text"]


@pytest.mark.parametrize(
    ("name", "label"),
    [
        ("temperature", "Temperatur"),
        ("humidity", "Luftfeuchtigkeit"),
        ("battery", "Batterie"),
        ("linkquality", "Funkqualität"),
        ("comfort_temperature_min", "Komfortbereich: untere Temperatur"),
        ("comfort_temperature_max", "Komfortbereich: obere Temperatur"),
        ("comfort_humidity_min", "Komfortbereich: untere Luftfeuchtigkeit"),
        ("comfort_humidity_max", "Komfortbereich: obere Luftfeuchtigkeit"),
        ("temperature_calibration", "Korrektur der Temperatur"),
        ("humidity_calibration", "Korrektur der Luftfeuchtigkeit"),
        ("remote_sensors_state", "Fernwert anzeigen (ein/aus)"),
        # Runde 3: unverändert.
        ("remote_temperature", "Anzeige: Temperatur"),
        ("remote_humidity", "Anzeige: Luftfeuchtigkeit"),
        # Unbekannt: ohne Rohnamen (U7), der steht unter „Technische Details“.
        ("unbekannt_xy", "Weiteres Gerätefeld"),
    ],
)
def test_every_field_of_the_display_device_has_its_everyday_name(name: str, label: str) -> None:
    # Karte 4214B981, B4: Eine eigene Tabelle der Erwartung, nicht `FIELD_LABELS` selbst.
    from thermoctl.web.shared.controllers import field_label

    assert field_label(name) == label


# ---- Card 404D31D2: the map only shows, so "Bediengeräte" must reach every display -----------


def _controllers(client: object) -> dict[str, object]:
    response = _call(client, "GET", "/ui-api/controllers")  # type: ignore[arg-type]
    assert response.status_code == 200, response.text
    return response.json()  # type: ignore[no-any-return]


def _feed(client: object, display: Device, source: Device) -> object:
    return _call(client, "POST", "/ui-api/controllers/channel", {  # type: ignore[arg-type]
        "device_id": display.id, "property_name": "remote_temperature", "direction": "write",
        "kind": "sensor_temperature", "source_device_id": source.id,
    })


@pytest.mark.parametrize("in_a_room", [False, True])
def test_the_controllers_page_feeds_a_display_without_the_controller_role(
    angemeldeter_client: object, world: World, session: Session, in_a_room: bool
) -> None:
    """A display in no room, or one that only measures its room, takes a free sensor."""
    eink = _snzb(session, "Sonoff Display")
    if in_a_room:
        zone_mit_fuehler(session, world.b, eink)
    sensor = _free_sensor(session)

    listed = _controllers(angemeldeter_client)
    assert eink.id in [c["id"] for c in listed["controllers"]]  # type: ignore[attr-defined]
    assert sensor.id in [s["id"] for s in listed["source_devices"]]  # type: ignore[attr-defined]
    response = _feed(angemeldeter_client, eink, sensor)

    assert response.status_code == 200, response.text  # type: ignore[attr-defined]
    assert _channels(session, eink) == [
        ("remote_temperature", "write", "sensor_temperature", None, sensor.id)
    ]
    assert response.json()["orphaned"] == []  # type: ignore[attr-defined]


def test_a_room_manager_gets_no_display_or_sensor_outside_their_rooms(
    client_als: Als, world: World, session: Session
) -> None:
    eink = _snzb(session, "Sonoff Display")
    sensor = _free_sensor(session)
    client = _manage(client_als, world.a)

    listed = _controllers(client)
    assert eink.id not in [c["id"] for c in listed["controllers"]]  # type: ignore[attr-defined]
    assert sensor.id not in [s["id"] for s in listed["source_devices"]]  # type: ignore[attr-defined]
    assert _feed(client, eink, sensor).status_code == 404  # type: ignore[attr-defined]
    assert _channels(session, eink) == []


def test_a_room_manager_cannot_overwrite_a_channel_they_could_not_remove(
    angemeldeter_client: object, client_als: Als, world: World, session: Session
) -> None:
    """A display measuring room A that already shows room B stays as it is for a manager of A."""
    eink = _snzb(session, "Sonoff Display")
    zone_mit_fuehler(session, world.a, eink)
    saved = _call(angemeldeter_client, "POST", "/ui-api/controllers/channel", {  # type: ignore[arg-type]
        "device_id": eink.id, "property_name": "remote_temperature", "direction": "write",
        "kind": "zone_temperature", "zone_id": world.b.id,
    })
    assert saved.status_code == 200, saved.text
    before = _channels(session, eink)

    response = _call(_manage(client_als, world.a), "POST", "/ui-api/controllers/channel", {
        "device_id": eink.id, "property_name": "remote_temperature", "direction": "write",
        "kind": "zone_temperature", "zone_id": world.a.id,
    })

    assert response.status_code == 403, response.text
    session.expire_all()
    assert _channels(session, eink) == before
