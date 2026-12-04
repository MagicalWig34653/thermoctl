"""Round trip to the gateway-managed Zigbee2MQTT coordinator."""

import asyncio
import json
import ssl
from uuid import uuid4

import aiomqtt

from thermoctl.config import Settings
from thermoctl.db.datenpunkt_db import DatenpunktFehler


async def permit_join(settings: Settings, seconds: int) -> None:
    hostname = settings.mqtt_host
    if not hostname:
        raise DatenpunktFehler("Für Zigbee-Kopplung ist THERMOCTL_MQTT_HOST erforderlich.")
    base = settings.mqtt_base_topic.strip("/")
    response = f"{base}/bridge/response/permit_join"
    transaction = uuid4().hex
    password = settings.mqtt_password
    tls_context = (
        ssl.create_default_context(cafile=settings.mqtt_ca_cert)
        if settings.mqtt_tls else None
    )
    try:
        async with (
            asyncio.timeout(10),
            aiomqtt.Client(
                hostname=hostname, port=settings.mqtt_port, username=settings.mqtt_username,
                password=password.get_secret_value() if password else None,
                tls_context=tls_context,
            ) as client,
        ):
            await client.subscribe(response, qos=1)
            await client.publish(
                f"{base}/bridge/request/permit_join",
                json.dumps({"time": seconds, "transaction": transaction}),
                qos=1,
            )
            async for message in client.messages:
                payload = message.payload
                if not isinstance(payload, bytes):
                    continue  # pragma: no cover - MQTT transport delivers bytes
                try:
                    value = json.loads(payload)
                except (ValueError, UnicodeError):
                    continue
                if not isinstance(value, dict) or value.get("transaction") != transaction:
                    continue
                data = value.get("data")
                if (
                    value.get("status") == "ok"
                    and isinstance(data, dict)
                    and data.get("time") == seconds
                ):
                    return
                raise DatenpunktFehler("Zigbee2MQTT hat das Kopplungsfenster abgelehnt.")
    except (TimeoutError, aiomqtt.MqttError) as error:
        raise DatenpunktFehler("Zigbee2MQTT hat das Kopplungsfenster nicht bestätigt.") from error
