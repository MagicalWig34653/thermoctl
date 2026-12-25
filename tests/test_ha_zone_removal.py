"""E2E: ein gelöschter Raum verschwindet auch aus Home Assistant.

Echter `MqttClient` gegen den Fake-Broker über eine echte Verbindung; der Broker führt
wie ein echter Buch über die aufbewahrten (retained) Nachrichten. Gelöscht wird über
dieselbe Domänenfunktion wie in Oberfläche und REST.
"""

import asyncio
import contextlib
from collections.abc import AsyncIterator, Iterator
from datetime import datetime

import pytest
from sqlalchemy.orm import Session

from browser_tests.fake_mqtt import FakeBroker
from tests.helpers import create_settings, create_zone, source
from thermoctl.config import Settings
from thermoctl.domain.principal import Principal
from thermoctl.domain.zones import delete_zone
from thermoctl.integrations.mqtt.client import MqttClient
from thermoctl.services.publishing import PublicationState, cycle

NOW = datetime(2026, 8, 31, 7, 0)


async def _handler(topic: str, payload: bytes, **_: object) -> None:
    pass


async def _wait(condition) -> None:  # type: ignore[no-untyped-def]
    async with asyncio.timeout(10):
        while not condition():
            await asyncio.sleep(0.01)


@pytest.fixture
def broker() -> Iterator[FakeBroker]:
    fake = FakeBroker("zigbee2mqtt", {}, {})
    yield fake
    fake.close()


@contextlib.asynccontextmanager
async def _connected(broker: FakeBroker) -> AsyncIterator[MqttClient]:
    client = MqttClient(
        Settings(
            _env_file=None,
            database_url="sqlite://",
            secret_key="m" * 32,
            mqtt_enabled=True,
            mqtt_host="127.0.0.1",
            mqtt_port=broker.port,
        ),
        _handler,
    )
    task = asyncio.create_task(client.run())
    try:
        await _wait(lambda: client.connected)
        yield client
    finally:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task


def _configs(broker: FakeBroker, zone_id: int) -> set[str]:
    """Die beim Broker aufbewahrten Anmeldungen eines Raums."""
    return {
        topic
        for topic in dict(broker.retained)
        if topic.startswith("homeassistant/") and f"_zone_{zone_id}" in topic
    }


async def _publish(
    session: Session, client: MqttClient, broker: FakeBroker, state: PublicationState
) -> None:
    await cycle(session, client, state, "thermoctl", NOW)
    # QoS 0 kommt asynchron an: eine Markierung dahinter wartet auf alles davor.
    marker = f"test/marker/{len(broker.published)}"
    await client.publishing(marker, "x", switches=False)
    await _wait(lambda: marker in broker.published_topics())


def _delete(session: Session, zone) -> None:  # type: ignore[no-untyped-def]
    delete_zone(session, zone, Principal(user_id=None, token_id=None, grants=frozenset()))
    session.commit()


def _empty(broker: FakeBroker, topics: set[str]) -> set[str]:
    return {t for t, p in list(broker.published) if t in topics and p == b""}


@pytest.mark.anyio
async def test_a_deleted_zone_is_removed_at_the_broker(
    session: Session, broker: FakeBroker
) -> None:
    create_settings(session)
    source(session, "web")
    zone = create_zone(session, "weg")
    stays = create_zone(session, "bleibt")
    zone_id, state = zone.id, PublicationState()
    async with _connected(broker) as client:
        await _publish(session, client, broker, state)
        published = _configs(broker, zone_id)
        kept = _configs(broker, stays.id)
        assert {t.split("/")[1] for t in published} >= {
            "climate", "button", "sensor", "binary_sensor", "number"
        }

        _delete(session, zone)
        await _publish(session, client, broker, state)

        assert _empty(broker, published) == published
        assert _configs(broker, zone_id) == set()
        assert _configs(broker, stays.id) == kept


@pytest.mark.anyio
async def test_a_zone_deleted_without_a_broker_is_removed_after_a_restart(
    session: Session, broker: FakeBroker
) -> None:
    """Gelöscht, solange der Broker weg war, und danach neu gestartet: das Gedächtnis
    des Prozesses ist leer, die Anmeldungen liegen noch beim Broker."""
    create_settings(session)
    source(session, "web")
    zone = create_zone(session, "vergessen")
    zone_id = zone.id
    async with _connected(broker) as client:
        await _publish(session, client, broker, PublicationState())
        published = _configs(broker, zone_id)
        assert published

        _delete(session, zone)
        await _publish(session, client, broker, PublicationState())

        assert _empty(broker, published) == published
        assert _configs(broker, zone_id) == set()


@pytest.mark.anyio
async def test_a_removal_that_could_not_be_sent_is_retried(session: Session) -> None:
    """Ohne Verbindung meldet der Client `False`; der Raum darf dann nicht als
    abgemeldet gelten."""
    create_settings(session)
    source(session, "web")
    zone = create_zone(session, "nachholen")
    zone_id, state = zone.id, PublicationState()

    class Switchable:
        up = True

        def __init__(self) -> None:
            self.messages: list[tuple[str, str]] = []

        async def publishing(
            self, topic: str, payload: str, *, switches: bool, retained: bool = False
        ) -> bool:
            if self.up:
                self.messages.append((topic, payload))
            return self.up

    client = Switchable()
    await cycle(session, client, state, "thermoctl", NOW)
    published = {t for t, _ in client.messages if f"_zone_{zone_id}" in t}

    _delete(session, zone)
    client.up = False
    await cycle(session, client, state, "thermoctl", NOW)
    client.up, client.messages = True, []
    await cycle(session, client, state, "thermoctl", NOW)
    assert {t for t, p in client.messages if p == ""} == published

    client.messages = []
    await cycle(session, client, state, "thermoctl", NOW)
    assert not [t for t, p in client.messages if p == ""]
