"""Reception of water meters from the radio board over MQTT (card A47DD70E).

The adapter (`integrations/mqtt/meter_radio.py`), the in-memory inbox and the routing in
the MQTT client and the app. All meter numbers and counter values are invented; the
message formats follow the board firmware (zaehlerfunk at 6bc398c).
"""

import json
import logging
from datetime import datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.helpers import create_settings
from tests.test_mqtt_client import (
    FalscherClient,
    Message,
    MessageStream,
    Schleifenende,
    mqtt_settings,  # noqa: F401 - fixture
)
from thermoctl import app as app_module
from thermoctl.config import Settings
from thermoctl.db.models.metering import Meter, MeterDay, MeterPoint, MeterReadingRow
from thermoctl.integrations.mqtt import client as client_module
from thermoctl.integrations.mqtt.client import MqttClient
from thermoctl.integrations.mqtt.meter_radio import (
    SUBSCRIPTIONS,
    MeterGone,
    MeterRadio,
    ReceiverStatus,
    is_meter_topic,
)
from thermoctl.services import metering

D = Decimal
NOW = datetime(2026, 12, 24, 10, 15)


def config(number: str, kind: str = "Kaltwasser", unit: str = "m³") -> tuple[str, bytes]:
    topic = f"homeassistant/sensor/zaehlerfunk_{number}/total/config"
    payload = {
        "name": "Zählerstand",
        "unique_id": f"zaehlerfunk_{number}_total",
        "state_topic": f"zaehlerfunk/{number}",
        "value_template": "{{ value_json.total }}",
        "availability_topic": "zaehlerfunk/status",
        "device": {"identifiers": [f"zaehlerfunk_{number}"], "model": kind},
        "unit_of_measurement": unit,
        "device_class": "water",
        "state_class": "total_increasing",
    }
    return topic, json.dumps(payload).encode()


def values(
    number: str,
    total: str = "125.678",
    state: str = "In Ordnung",
    month: str = "123.4",
    flow: str = "0",
) -> tuple[str, bytes]:
    payload = (
        f'{{"flow":{flow},"month":{month},"signal":-71,"state":"{state}","total":{total}}}'
    )
    return f"zaehlerfunk/{number}", payload.encode()


def test_config_and_values_become_a_reading() -> None:
    radio = MeterRadio()
    assert radio.read(*config("0A1B2C3D"), None) is None
    # The first live value after the announcement may be a repeated one.
    radio.read(*values("0A1B2C3D"), NOW)

    reading = radio.read(*values("0A1B2C3D", flow="12.5"), NOW)

    assert reading == metering.MeterReading(
        source="mqtt",
        external_id="0A1B2C3D",
        kind="cold_water",
        unit="m3",
        value=D("125.678"),
        received_at=NOW,
        month_end_value=D("123.4"),
        month_end_date=None,
        flow=D("12.5"),
        fault=None,
        signal=-71,
    )


@pytest.mark.parametrize(
    "state,fault",
    [
        ("In Ordnung", None),
        ("Kein Durchfluss", "no_flow"),
        ("Batterie schwach", "battery_low"),
        ("Zähler meldet eine Störung", "meter_fault"),
        ("Etwas Neues", None),
    ],
)
def test_the_state_text_of_the_board_becomes_a_fixed_code(state: str, fault: str | None) -> None:
    radio = MeterRadio()
    radio.read(*config("0A1B2C3D", "Warmwasser"), NOW)
    reading = radio.read(*values("0A1B2C3D", state=state), None)
    assert isinstance(reading, metering.MeterReading)
    assert (reading.kind, reading.fault, reading.received_at) == ("hot_water", fault, None)


@pytest.mark.parametrize(
    "kind,unit",
    [
        ("Wärmezähler", "kWh"),
        ("Heizkostenverteiler", "m³"),
        ("Kaltwasser", "L"),
        ("Funkgerät", "m³"),
    ],
)
def test_only_water_meters_are_offered(kind: str, unit: str) -> None:
    radio = MeterRadio()
    # A meter that stops being water (or changes its unit) is no longer read.
    radio.read(*config("0A1B2C3D"), NOW)
    radio.read(*config("0A1B2C3D", kind, unit), NOW)
    assert radio.read(*values("0A1B2C3D"), NOW) is None


def test_a_value_that_follows_a_live_announcement_is_a_resend_of_unknown_age() -> None:
    """After a new connection (and after a rename) the board announces a meter again and
    repeats its last value, however old, without the retain flag."""
    radio = MeterRadio()
    radio.read(*config("0A1B2C3D"), NOW)
    radio.read(*config("FFFF0001"), None)

    def received(number: str) -> datetime | None:
        value = radio.read(*values(number), NOW)
        assert isinstance(value, metering.MeterReading)
        return value.received_at

    # A retained announcement counts too: after a broker restart the board may announce
    # before thermoctl listens, and repeat its value afterwards.
    assert received("FFFF0001") is None
    assert received("FFFF0001") == NOW
    assert received("0A1B2C3D") is None
    assert received("0A1B2C3D") == NOW
    # A withdrawn meter leaves nothing behind.
    radio.read(*config("0A1B2C3D"), NOW)
    radio.read("zaehlerfunk/0A1B2C3D", b"", NOW)
    radio.read(*config("0A1B2C3D", "Funkgerät"), NOW)
    assert radio._repeating == set()


def test_a_retained_value_does_not_stand_in_for_the_repetition() -> None:
    """The retained copy of a value can arrive between the announcement and the value the
    board repeats; the repetition still has to be recognised."""
    radio = MeterRadio()
    radio.read(*config("0A1B2C3D"), NOW)
    radio.read(*values("0A1B2C3D"), None)

    repeated = radio.read(*values("0A1B2C3D"), NOW)

    assert isinstance(repeated, metering.MeterReading)
    assert repeated.received_at is None


def test_values_without_a_known_kind_are_ignored() -> None:
    assert MeterRadio().read(*values("0A1B2C3D"), NOW) is None


@pytest.mark.parametrize(
    "topic,payload",
    [
        ("zaehlerfunk/0A1B2C3D", b"not json"),
        ("zaehlerfunk/0A1B2C3D", b"[1]"),
        ("zaehlerfunk/0A1B2C3D", b'{"total":null}'),
        ("zaehlerfunk/0A1B2C3D", b'{"total":"12"}'),
        ("zaehlerfunk/0A1B2C3D", b'{"total":true}'),
        ("zaehlerfunk/0A1B2C3D", b'{"total":-1}'),
        ("zaehlerfunk/0A1B2C3D", b'{"total":NaN}'),
        ("zaehlerfunk/0A1B2C3D", b'{"total":1e99999}'),
        ("zaehlerfunk/0A1B2C3D", b"\xff"),
        ("zaehlerfunk/0A1B2C3D", b"[" * 100_000),
        ("zaehlerfunk/not-a-number", b'{"total":1}'),
        ("zaehlerfunk/0A1B2C3D/extra", b'{"total":1}'),
        ("homeassistant/sensor/zaehlerfunk_0A1B2C3D/total/config", b"not json"),
        ("homeassistant/sensor/zaehlerfunk_0A1B2C3D/total/config", b'{"device":"x"}'),
        ("homeassistant/sensor/another_device/total/config", b'{"device":{}}'),
        ("zaehlerfunk/status", b"starting"),
    ],
)
def test_unusable_messages_are_ignored(topic: str, payload: bytes) -> None:
    radio = MeterRadio()
    radio.read(*config("0A1B2C3D"), NOW)
    if "config" in topic and "zaehlerfunk_" in topic:
        # A broken announcement must not leave the old kind in place.
        assert radio.read(topic, payload, NOW) is None
        assert radio.read(*values("0A1B2C3D"), NOW) is None
    else:
        assert radio.read(topic, payload, NOW) is None


def test_broken_optional_fields_do_not_lose_the_counter() -> None:
    radio = MeterRadio()
    radio.read(*config("0A1B2C3D"), NOW)
    reading = radio.read(
        "zaehlerfunk/0A1B2C3D",
        b'{"total":7,"month":null,"flow":"x","state":3,"signal":1.5}',
        NOW,
    )
    assert isinstance(reading, metering.MeterReading)
    assert reading.value == D(7)
    assert (reading.month_end_value, reading.flow, reading.fault, reading.signal) == (
        None,
        None,
        None,
        None,
    )


def test_status_and_withdrawal() -> None:
    radio = MeterRadio()
    assert radio.read("zaehlerfunk/status", b"online", NOW) == ReceiverStatus(online=True)
    assert radio.read("zaehlerfunk/status", b"offline", NOW) == ReceiverStatus(online=False)
    radio.read(*config("0A1B2C3D"), NOW)
    # Unmarking a meter on the board sends empty retained messages.
    assert radio.read("zaehlerfunk/0A1B2C3D", b"", NOW) == MeterGone("0A1B2C3D")
    assert radio.read(*values("0A1B2C3D"), NOW) is None


def test_meter_topics_and_subscriptions() -> None:
    assert SUBSCRIPTIONS == ("homeassistant/sensor/+/total/config", "zaehlerfunk/+")
    assert is_meter_topic("zaehlerfunk/status")
    assert is_meter_topic("homeassistant/sensor/zaehlerfunk_0A1B2C3D/total/config")
    assert not is_meter_topic("zigbee2mqtt/zaehlerfunk")
    assert not is_meter_topic("homeassistant/status")


# -- inbox and storage -------------------------------------------------------------------


def reading(
    value: str, at: datetime | None, number: str = "0A1B2C3D"
) -> metering.MeterReading:
    return metering.MeterReading(
        source="mqtt",
        external_id=number,
        kind="cold_water",
        unit="m3",
        value=D(value),
        received_at=at,
    )


def test_an_unadopted_meter_stays_in_memory(session: Session) -> None:
    create_settings(session)
    inbox = metering.MeterInbox()

    assert metering.take_in(session, inbox, reading("5", None)) == "unknown"
    assert metering.take_in(session, inbox, reading("6", NOW)) == "unknown"

    assert inbox.discovered() == (reading("6", NOW),)
    for table in (MeterPoint, Meter, MeterReadingRow, MeterDay):
        assert session.scalars(select(table)).all() == []
    # A redelivery after a reconnect does not replace what was received live.
    metering.take_in(session, inbox, reading("6", None))
    assert inbox.discovered() == (reading("6", NOW),)


def test_adopting_removes_the_meter_from_the_inbox(session: Session) -> None:
    create_settings(session)
    inbox = metering.MeterInbox()
    metering.take_in(session, inbox, reading("100", NOW))
    metering.adopt_meter(
        session,
        name="Cold water",
        kind="cold_water",
        source="mqtt",
        external_id="0A1B2C3D",
        start_value=D("100"),
        at=NOW,
    )

    later = NOW + timedelta(minutes=5)
    assert metering.take_in(session, inbox, reading("100.1", later)) == "booked"

    assert inbox.discovered() == ()
    assert session.scalars(select(MeterReadingRow.value)).all() == [D("100.1")]


def test_the_inbox_is_bounded() -> None:
    inbox = metering.MeterInbox()
    for index in range(metering.MAX_DISCOVERED + 5):
        inbox.note(reading("1", NOW, f"{index:08X}"))
    assert len(inbox.discovered()) == metering.MAX_DISCOVERED
    # A known one is still updated when full.
    inbox.note(reading("2", NOW, "00000000"))
    assert inbox.discovered()[0].value == D(2)


def test_the_inbox_remembers_since_when_the_receiver_is_there() -> None:
    inbox = metering.MeterInbox()
    assert inbox.receiver("mqtt") is None
    inbox.set_receiver("mqtt", True, NOW)
    inbox.set_receiver("mqtt", True, NOW + timedelta(hours=1))
    assert inbox.receiver("mqtt") == (True, NOW)
    inbox.set_receiver("mqtt", False, NOW + timedelta(hours=2))
    assert inbox.receiver("mqtt") == (False, NOW + timedelta(hours=2))


# -- MQTT client and app routing ---------------------------------------------------------


@pytest.fixture
def fake_broker(monkeypatch: pytest.MonkeyPatch) -> None:
    FalscherClient.instanzen = []
    FalscherClient.stroeme = []
    monkeypatch.setattr(client_module.aiomqtt, "Client", FalscherClient)


class Retained(Message):
    def __init__(self, topic: str, payload: bytes, retain: bool) -> None:
        super().__init__(topic, payload)
        self.retain = retain


@pytest.mark.anyio
async def test_the_client_hands_meter_messages_over_with_the_retain_flag(
    mqtt_settings: Settings,  # noqa: F811
    fake_broker: None,
) -> None:
    FalscherClient.stroeme = [
        MessageStream(
            [
                Retained("zaehlerfunk/status", b"online", True),
                Retained("zaehlerfunk/status", b"offline", False),
                Message("testbasis/Sensor", b"other"),
            ]
        )
    ]
    meters: list[tuple[str, bytes, bool]] = []
    others: list[str] = []

    async def meter_handler(topic: str, payload: bytes, retained: bool) -> None:
        meters.append((topic, payload, retained))

    async def handler(topic: str, payload: bytes, **_: object) -> None:
        others.append(topic)
        raise Schleifenende

    with pytest.raises(Schleifenende):
        await MqttClient(mqtt_settings, handler, meter_handler=meter_handler).run()

    assert meters == [
        ("zaehlerfunk/status", b"online", True),
        ("zaehlerfunk/status", b"offline", False),
    ]
    assert others == ["testbasis/Sensor"]
    assert set(SUBSCRIPTIONS) <= set(FalscherClient.instanzen[0].abonniert)


@pytest.mark.parametrize("external_zigbee", [False, True])
def test_meters_are_subscribed_on_the_primary_broker(
    mqtt_settings: Settings,  # noqa: F811
    external_zigbee: bool,
) -> None:
    async def meter_handler(topic: str, payload: bytes, retained: bool) -> None:
        pass

    async def handler(topic: str, payload: bytes) -> None:
        pass

    if external_zigbee:
        mqtt_settings.z2m_external_host = "external.example.invalid"
    client = MqttClient(mqtt_settings, handler, meter_handler=meter_handler)
    assert set(SUBSCRIPTIONS) <= set(client._subscriptions())
    assert not set(SUBSCRIPTIONS) & set(MqttClient(mqtt_settings, handler)._subscriptions())


def app_stub(session: Session) -> SimpleNamespace:
    return SimpleNamespace(
        state=SimpleNamespace(
            session_factory=lambda: Session(
                session.connection(), join_transaction_mode="create_savepoint"
            ),
            meter_radio=MeterRadio(),
            meter_inbox=metering.MeterInbox(),
        )
    )


@pytest.mark.anyio
async def test_the_app_stores_only_what_was_received_live(
    session: Session, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    create_settings(session)
    monkeypatch.setattr(app_module, "utcnow", lambda: NOW)
    metering.adopt_meter(
        session,
        name="Cold water",
        kind="cold_water",
        source="mqtt",
        external_id="0A1B2C3D",
        start_value=D("125"),
        at=NOW - timedelta(hours=1),
    )
    app = app_stub(session)

    with caplog.at_level(logging.DEBUG):
        await app_module._process_meter_message(app, "zaehlerfunk/status", b"online", True)
        await app_module._process_meter_message(app, *config("0A1B2C3D"), True)
        await app_module._process_meter_message(app, *values("0A1B2C3D"), True)
        assert session.scalars(select(MeterReadingRow)).all() == []

        # The first live value after an announcement may be an old one the board repeats.
        await app_module._process_meter_message(app, *values("0A1B2C3D"), False)
        assert session.scalars(select(MeterReadingRow)).all() == []

        await app_module._process_meter_message(app, *values("0A1B2C3D"), False)
        assert session.scalars(select(MeterReadingRow.value)).all() == [D("125.678")]

        await app_module._process_meter_message(app, *config("FFFF0001"), True)
        await app_module._process_meter_message(app, *values("FFFF0001"), True)
        assert [r.external_id for r in app.state.meter_inbox.discovered()] == ["FFFF0001"]
        await app_module._process_meter_message(app, "zaehlerfunk/FFFF0001", b"", False)
        assert app.state.meter_inbox.discovered() == ()

    assert app.state.meter_inbox.receiver("mqtt") == (True, NOW)
    for secret in ("0A1B2C3D", "FFFF0001", "125.678"):
        assert secret not in caplog.text + repr([r.__dict__ for r in caplog.records])


@pytest.mark.anyio
async def test_a_failing_store_logs_neither_number_nor_value(
    session: Session, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    def broken(*arguments: object) -> str:
        raise RuntimeError("0A1B2C3D 125.678")

    monkeypatch.setattr(metering, "take_in", broken)
    app = app_stub(session)
    await app_module._process_meter_message(app, *config("0A1B2C3D"), True)

    with caplog.at_level(logging.DEBUG):
        await app_module._process_meter_message(app, *values("0A1B2C3D"), False)

    (record,) = [r for r in caplog.records if r.name == "thermoctl.app"]
    assert record.levelno == logging.ERROR
    assert record.__dict__["error"] == "RuntimeError"
    for secret in ("0A1B2C3D", "125.678"):
        assert secret not in caplog.text + repr(record.__dict__)
