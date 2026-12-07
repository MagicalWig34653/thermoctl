"""B6: the shipped broker ACL, checked against a real mosquitto and the real pairing call."""

import asyncio
import json
import shutil
import subprocess
from pathlib import Path
from uuid import uuid4

import aiomqtt
import pytest

from thermoctl.config import Settings
from thermoctl.db.datenpunkt_db import DatenpunktFehler
from thermoctl.integrations.mqtt.pairing import permit_join

ACL = Path(__file__).resolve().parents[1] / "docs" / "gateway-mosquitto.acl"
REQUEST = "zigbee2mqtt/bridge/request/permit_join"
RESPONSE = "zigbee2mqtt/bridge/response/permit_join"
USERS = ("kopplung", "zigbee2mqtt", "thermoctl", "fremd")


@pytest.fixture(scope="module")
def broker():
    docker = shutil.which("docker")
    if docker is None or subprocess.run([docker, "info"], capture_output=True).returncode:  # noqa: S603
        pytest.skip("mosquitto braucht Docker")
    name = f"thermoctl-acl-{uuid4().hex[:8]}"
    acl = ACL.read_bytes()  # before anything is started
    # Paths inside the throwaway broker container.
    users = " && ".join(
        f"mosquitto_passwd -b {'-c ' if user == USERS[0] else ''}/tmp/p {user} test-{user}"  # noqa: S108
        for user in USERS
    )
    script = (
        f"umask 077; cat > /tmp/acl; {users} && printf '%s\\n' 'listener 1883' "  # noqa: S108
        "'allow_anonymous false' 'password_file /tmp/p' 'acl_file /tmp/acl' > /tmp/c && "
        "chown mosquitto:mosquitto /tmp/p /tmp/acl && chmod 644 /tmp/c && "
        "exec mosquitto -c /tmp/c"
    )
    process = subprocess.Popen(  # noqa: S603 - fixed arguments
        [docker, "run", "--rm", "-i", "--name", name, "-p", "127.0.0.1::1883",
         "--entrypoint", "sh", "eclipse-mosquitto:2", "-ec", script],
        stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    try:
        assert process.stdin is not None
        process.stdin.write(acl)
        process.stdin.close()
        for _ in range(600):
            logs = subprocess.run(  # noqa: S603
                [docker, "logs", name], capture_output=True, text=True,
            )
            if " running" in logs.stdout + logs.stderr:
                break
            assert process.poll() is None, "mosquitto ist nicht gestartet"
            subprocess.run(["/bin/sleep", "0.2"], check=True)  # noqa: S603
        port = subprocess.run(  # noqa: S603
            [docker, "port", name, "1883/tcp"], capture_output=True, text=True, check=True,
        ).stdout.split(":")[-1]
        yield int(port)
    finally:
        subprocess.run([docker, "rm", "-f", name], capture_output=True)  # noqa: S603
        process.wait(timeout=30)


def _client(port, user):
    return aiomqtt.Client("127.0.0.1", port, username=user, password=f"test-{user}")


async def _answer(port, user, ready):
    """Answers the next pairing request this user can see; blind users guess."""
    async with _client(port, user) as client:
        await client.subscribe("zigbee2mqtt/#", qos=1)
        ready.set()
        async for message in client.messages:
            if str(message.topic) != REQUEST:
                continue
            request = json.loads(message.payload)
            await client.publish(RESPONSE, json.dumps({
                "status": "ok", "data": {"time": request["time"]},
                "transaction": request["transaction"],
            }), qos=1)


async def _pair_against(port, responder):
    ready = asyncio.Event()
    task = asyncio.create_task(_answer(port, responder, ready))
    try:
        await asyncio.wait_for(ready.wait(), 10)
        settings = Settings(
            mqtt_host="127.0.0.1", mqtt_port=port, mqtt_username="kopplung",
            mqtt_password="test-kopplung",
        )
        await permit_join(settings, 0)
    finally:
        task.cancel()


def test_zigbee2mqtt_can_confirm(broker):
    asyncio.run(_pair_against(broker, "zigbee2mqtt"))


@pytest.mark.parametrize("attacker", ["thermoctl", "fremd"])
def test_nobody_else_can_forge_the_confirmation(broker, attacker):
    with pytest.raises(DatenpunktFehler, match="nicht bestätigt"):
        asyncio.run(_pair_against(broker, attacker))


def test_a_forger_who_knows_the_transaction_is_still_refused(broker):
    async def forge():
        async with _client(broker, "kopplung") as watcher, _client(broker, "fremd") as attacker:
            await watcher.subscribe(RESPONSE, qos=1)
            await attacker.publish(RESPONSE, "{}", qos=1)
            with pytest.raises(TimeoutError):
                async with asyncio.timeout(2):
                    await anext(aiter(watcher.messages))

    asyncio.run(forge())


@pytest.mark.parametrize("topic", ["thermoctl/zone/1/state", "homeassistant/climate/a/config"])
def test_the_heating_service_keeps_its_own_topics(broker, topic):
    """N3: the template must not cut thermoctl off from its own and discovery topics."""
    async def roundtrip():
        async with _client(broker, "thermoctl") as client:
            await client.subscribe(topic, qos=1)
            await client.publish(topic, "x", qos=1)
            async with asyncio.timeout(5):
                assert (await anext(aiter(client.messages))).payload == b"x"

    asyncio.run(roundtrip())
