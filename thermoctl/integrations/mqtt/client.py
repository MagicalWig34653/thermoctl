"""Receiving MQTT client with persistent reconnection."""

import asyncio
import logging
import ssl
import time
from collections.abc import Awaitable, Callable, Sequence
from typing import Any, Protocol

import aiomqtt

from thermoctl.config import EXTERNAL_ZIGBEE_ID_ROOT, LOCAL_ZIGBEE_ID_ESCAPE, Settings
from thermoctl.integrations.mqtt import meter_radio
from thermoctl.integrations.mqtt.zigbee2mqtt import (
    health_request_topic,
    health_response_topic,
    namespaced_device_id,
    request_topic,
    subscriptions,
)

log = logging.getLogger(__name__)


async def sleep(seconds: float) -> None:
    """Waits before the next connection attempt."""
    await asyncio.sleep(seconds)


def now() -> float:
    """Monotone Zeit für die Frage, wie lange eine Verbindung gehalten hat.

    Eine eigene Funktion, damit Tests sie ersetzen können — wie `sleep` daneben.
    Monoton und nicht die Uhrzeit: Eine Zeitumstellung darf die Bewertung einer
    Verbindung nicht verändern.
    """
    return time.monotonic()


# Ab dieser Dauer gilt eine Verbindung als getragen, und der Abstand fällt auf eine
# Sekunde zurück. Vorher zählte stattdessen, ob eine Nachricht angekommen war -- und
# genau daran ging die Erkennung vorbei: Zigbee2MQTT hält auf `bridge/state` eine
# retained Nachricht, die bei **jedem** Verbindungsaufbau sofort zugestellt wird. Wer
# gleich danach hinausgeworfen wird, hat trotzdem etwas empfangen, und der Abstand
# wurde jedes Mal zurückgesetzt: eine Endlosschleife im Sekundentakt.
STABLE_AFTER_S = 30.0

# Nach so vielen kurzlebigen Verbindungen hintereinander wird der wahrscheinlichste
# Grund einmal ausgeschrieben. Nicht bei der ersten -- ein einzelner Abbruch ist
# Alltag --, und nicht bei jeder, sonst wäre der Hinweis selbst wieder das Rauschen.
NAME_THE_CAUSE_AFTER = 3

# A broken connection often stays unnoticed by TCP; the MQTT ping finds it after one and a
# half to two of these intervals -- within a control cycle instead of after two minutes.
KEEPALIVE_S = 20

# A switching command counts as sent once the broker has confirmed it, or as failed after
# this time. Short, because the control loop waits for it.
SWITCH_ACK_TIMEOUT_S = 5.0


class MessageHandler(Protocol):
    """`retained`: the broker had stored this message and sends it on every new connection."""

    async def __call__(self, topic: str, payload: bytes, *, retained: bool = False) -> None: ...


def _refused(granted: object) -> bool:
    """Whether the broker's answer to one subscription is a refusal (MQTT 3 and 5)."""
    codes: Sequence[Any] = granted if isinstance(granted, (tuple, list)) else ()
    return any(getattr(code, "value", code) >= 128 for code in codes)


class MqttClient:
    def __init__(
        self,
        settings: Settings,
        handler: MessageHandler,
        *,
        switching_allowed: bool = False,
        extra_subscriptions: list[str] | None = None,
        external: bool = False,
        on_disconnect: Callable[[], None] | None = None,
        check_coordinator: bool = False,
        meter_handler: Callable[[str, bytes, bool], Awaitable[None]] | None = None,
    ) -> None:
        """`switching_allowed` is the hard limit of the dry run -- for switching.

        It applies to messages that move a valve (`switches=True`). As long as it is
        False, none of those go out, even if a caller demands it. Two bolts instead of
        one, because an inhabited apartment hangs behind the valve, and a single
        forgotten caller would otherwise be enough: this one here when the client is
        built, the second one on every call in `integrations/aktoren.py`.

        **State messages and the Home Assistant registration are not affected.** Up
        until now this bolt blocked every publication, including those. That was
        correct as long as nothing at all was sent -- but it made the dry run
        unverifiable: you could only try out the integration after arming the plant,
        i.e. exactly when an error would no longer have been harmless. A state message
        doesn't move anything.
        """
        self._settings = settings
        self._external = external
        self._on_disconnect = on_disconnect
        base = settings.z2m_external_base_topic if external else settings.mqtt_base_topic
        self._health_request_topic = health_request_topic(base) if check_coordinator else None
        self._health_subscriptions = [health_response_topic(base)] if check_coordinator else []
        self._host = settings.z2m_external_host if external else settings.mqtt_host
        self._port = settings.z2m_external_port if external else settings.mqtt_port
        self._client_id = (
            settings.z2m_external_client_id or f"{settings.mqtt_client_id}-z2m"
            if external else settings.mqtt_client_id
        )
        self._write_topics: dict[str, str] = {}
        if external and settings.z2m_external_allow_switching:
            base = settings.z2m_external_base_topic
            prefix = settings.external_zigbee_device_prefix()
            self._write_topics = {
                f"{base}/{namespaced_device_id(prefix, name)}/set": f"{base}/{name}/set"
                for name in settings.z2m_external_devices
            }
        self._connection_generation = 0
        self._handler = handler
        # Water meter messages also need the retain flag; only the primary broker has them.
        self._meter_handler = meter_handler
        self._switching_allowed = switching_allowed
        # Beyond the Zigbee2MQTT subscriptions: our own command topics. They are not
        # in `abonnements()`, because that delivers the four deliberately narrow
        # Zigbee2MQTT topics and nothing else.
        self._extra_subscriptions = list(extra_subscriptions or [])
        self._client: aiomqtt.Client | None = None

    @property
    def connected(self) -> bool:
        return self._client is not None

    @property
    def connection_generation(self) -> int:
        return self._connection_generation

    def _tls_context(self) -> ssl.SSLContext | None:
        settings = self._settings
        if self._external:
            return (
                ssl.create_default_context(cafile=settings.z2m_external_ca_cert)
                if settings.z2m_external_tls else None
            )
        if not settings.mqtt_tls:
            return None
        return ssl.create_default_context(cafile=settings.mqtt_ca_cert)

    def _newer_client(self) -> aiomqtt.Client:
        settings = self._settings
        if self._host is None:
            raise ValueError("MQTT ist aktiviert, aber THERMOCTL_MQTT_HOST fehlt")
        password = settings.z2m_external_password if self._external else settings.mqtt_password
        password_text = password.get_secret_value() if password is not None else None
        password_file = settings.z2m_external_password_file
        if self._external and password_text is None and password_file is not None:
            password_text = password_file.read_text(encoding="utf-8").rstrip("\r\n")
        return aiomqtt.Client(
            hostname=self._host,
            port=self._port,
            username=settings.z2m_external_username if self._external else settings.mqtt_username,
            password=password_text,
            identifier=self._client_id,
            tls_context=self._tls_context(),
            keepalive=KEEPALIVE_S,
        )

    def _subscriptions(self) -> list[str]:
        settings = self._settings
        if self._external:
            base = settings.z2m_external_base_topic
            return [
                f"{base}/bridge/devices",
                f"{base}/bridge/state",
                # Answer to our own network-map request (`request_topic`), nothing else.
                f"{base}/bridge/response/networkmap",
                *self._health_subscriptions,
                *(f"{base}/{name}" for name in settings.z2m_external_devices),
                *(f"{base}/{name}/availability" for name in settings.z2m_external_devices),
            ]
        extra = [*self._extra_subscriptions]
        if self._meter_handler is not None:
            extra += meter_radio.SUBSCRIPTIONS
        if settings.z2m_external_host is not None:
            return extra
        return [
            *subscriptions(settings.mqtt_base_topic),
            *extra,
            *self._health_subscriptions,
        ]

    async def run(self) -> None:
        """Receives messages and reconnects indefinitely after errors."""
        enabled = self._host is not None if self._external else self._settings.mqtt_enabled
        if not enabled:
            log.info("MQTT-Empfang ist deaktiviert")
            return

        interval = 1.0
        short_lived = 0
        while True:
            connected_at: float | None = None
            try:
                client = self._newer_client()
                async with client:
                    connected_at = now()
                    log.info(
                        "MQTT-Verbindung hergestellt",
                        extra={"host": self._host, "port": self._port},
                    )

                    for topic in self._subscriptions():
                        # A refusal is an answer, not an error: without this line the only
                        # symptom would be devices that stay silent.
                        if _refused(await client.subscribe(topic)):
                            log.error(
                                "MQTT-Broker hat ein Abonnement abgelehnt; Rechte prüfen",
                                extra={"topic": topic, "host": self._host},
                            )
                    self._client = client
                    self._connection_generation += 1
                    async for message in client.messages:
                        topic = str(message.topic)
                        try:
                            if (
                                self._meter_handler is not None
                                and meter_radio.is_meter_topic(topic)
                            ):
                                await self._meter_handler(
                                    topic, bytes(message.payload), bool(message.retain)
                                )
                            else:
                                await self._handler(
                                    topic, bytes(message.payload),
                                    retained=bool(message.retain),
                                )
                        except Exception:
                            log.exception(
                                "MQTT-Nachricht konnte nicht verarbeitet werden",
                                extra={"topic": topic},
                            )
            except Exception:
                # Vollständiger Stapel nur beim ersten Mal einer Serie. Derselbe
                # Traceback im Sekundentakt begräbt jede andere Meldung im Log -- und
                # die eine Zeile, die zählt, steht dann weiter unten.
                melden = log.exception if short_lived == 0 else log.error
                melden(
                    "MQTT-Verbindung verloren; neuer Versuch folgt",
                    extra={
                        "host": self._host,
                        "port": self._port,
                        "wartezeit_s": interval,
                    },
                )
            finally:
                self._client = None
                if self._on_disconnect is not None:
                    self._on_disconnect()

            held_s = 0.0 if connected_at is None else now() - connected_at
            if held_s >= STABLE_AFTER_S:
                # Eine Verbindung, die getragen hat, setzt den Abstand zurück: Wer nach
                # Tagen einmal abbricht, soll nach einer Sekunde zurück sein, nicht
                # nach einer Minute.
                interval, short_lived = 1.0, 0
            else:
                short_lived += 1
                if short_lived == NAME_THE_CAUSE_AFTER:
                    log.error(
                        "MQTT-Verbindung bricht sofort wieder ab. Haeufigste Ursache: "
                        "ein zweiter Client mit derselben Kennung -- dann werfen sich "
                        "beide gegenseitig hinaus, endlos. Jede Instanz braucht eine "
                        "eigene MQTT-Client-Kennung (THERMOCTL_MQTT_CLIENT_ID bzw. "
                        "THERMOCTL_Z2M_EXTERNAL_CLIENT_ID).",
                        extra={
                            "client_id": self._client_id,
                            "host": self._host,
                            "verbindungsdauer_s": round(held_s, 1),
                        },
                    )

            await sleep(interval)
            interval = min(interval * 2, 60.0)

    async def publishing(
        self, topic: str, payload: str, *, switches: bool, retained: bool = False
    ) -> bool:
        """Sends a message. `switches=True` additionally requires the bolt.

        `switches` describes what the message **does**, not how urgently the caller
        means it: a valve command moves something, a state message doesn't. The
        parameter used to be called `scharf` and meant both at once -- the caller had
        to set it, *and* the client had to be built armed. That put the state message
        under the same lock as the valve command.
        """
        if self._external:
            if topic in (
                request_topic(self._settings.z2m_external_base_topic), self._health_request_topic
            ):
                # These reads require neither switching rights nor an allowlisted device.
                if switches or retained:
                    return False
            else:
                wire_topic = self._write_topics.get(topic)
                if not switches or retained or wire_topic is None:
                    return False
                topic = wire_topic
        else:
            base = f"{self._settings.mqtt_base_topic.rstrip('/')}/"
            local = base + LOCAL_ZIGBEE_ID_ESCAPE
            if topic.startswith(local):
                topic = base + topic.removeprefix(local)
            elif topic.startswith(base + EXTERNAL_ZIGBEE_ID_ROOT):
                # Old room assignments may remain when the external source is removed.
                return False
        if switches and not self._switching_allowed:
            log.warning(
                "Trockenlauf: Schaltbefehl abgewiesen, obwohl der Aufrufer ihn "
                "verlangt hat",
                extra={"topic": topic},
            )
            return False
        if self._client is None:
            log.error("MQTT-Nachricht kann ohne Verbindung nicht veroeffentlicht werden")
            return False
        # `behalten` belongs on the publish call, not in the discovery payload: the
        # `retain` key there means "send *commands* with the retain flag" in Home
        # Assistant -- a retained command would be redelivered and re-executed on
        # every reconnect. Retain belongs on registration and state: without it, Home
        # Assistant shows an empty card after a restart until this service sends
        # something the next time.
        if switches:
            await self._client.publish(
                topic, payload, qos=1, retain=retained, timeout=SWITCH_ACK_TIMEOUT_S
            )
        else:
            await self._client.publish(topic, payload, retain=retained)
        return True
