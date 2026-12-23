"""MQTT contracts: command topics, subscriptions, Zigbee2MQTT trimming, discovery."""

from decimal import Decimal as D
from typing import Any

from common import case, case_file

from thermoctl.integrations.mqtt import commands, publication, zigbee2mqtt

FOLDER = "thermoctl/integrations/mqtt/"


def _commands() -> list[dict[str, Any]]:
    requests = [
        ("thermoctl/zones/1/command/setpoint", "21.5"),
        ("thermoctl/zones/1/command/setpoint", " 21,5 "),
        ("thermoctl/zones/1/command/setpoint", "warm"),
        ("thermoctl/zones/1/command/setpoint", ""),
        ("thermoctl/zones/1/command/setpoint/3", "21"),
        ("thermoctl/zones/2/command/temporary_setpoint", "19"),
        ("thermoctl/zones/1/command/operating_mode", "auto"),
        ("thermoctl/zones/1/command/operating_mode", "manual"),
        ("thermoctl/zones/1/command/operating_mode", "off"),
        ("thermoctl/zones/1/command/operating_mode", "heat"),
        ("thermoctl/zones/1/command/boost", "PRESS"),
        ("thermoctl/zones/1/command/cancel_override", ""),
        ("thermoctl/zones/1/command/mode/3", "18.0"),
        ("thermoctl/zones/1/command/mode/0", "18.0"),
        ("thermoctl/zones/1/command/mode", "18.0"),
        ("thermoctl/zones/1/command/parameter/hysteresis_k", "0.4"),
        ("thermoctl/zones/1/command/parameter/Bad", "1"),
        ("thermoctl/zones/1/command/parameter", "1"),
        ("thermoctl/zones/0/command/setpoint", "21"),
        ("thermoctl/zones/x/command/setpoint", "21"),
        ("other/zones/1/command/setpoint", "21"),
        ("thermoctl/zones/1/command/unknown", "1"),
        ("thermoctl/zones/1/state", "1"),
    ]
    cases = []
    for index, (topic, payload) in enumerate(requests):
        expected: dict[str, Any] = {"addressed_to_us": commands.ist_command(topic, "thermoctl")}
        try:
            expected["command"] = commands.split_topic(topic, payload.encode(), "thermoctl")
        except commands.CommandError as error:
            expected["error"] = str(error)
        cases.append(case(f"command_{index:02}",
                          {"topic": topic, "payload": payload, "prefix": "thermoctl"}, expected))
    return cases


def _topics() -> list[dict[str, Any]]:
    cases = []
    for base in ("zigbee2mqtt", "/home/z2m/"):
        clean = base.strip("/")
        for index, suffix in enumerate((
            "bridge/devices", "bridge/state", "bridge/response/networkmap", "bridge/logging",
            "bridge", "", "sensor-a", "sensor-a/availability", "sensor-a/set",
            "floor/sensor-a", "/availability",
        )):
            topic = f"{clean}/{suffix}"
            cases.append(case(f"trim_{clean}_{index:02}", {"topic": topic, "base": base},
                              zigbee2mqtt.trim(topic, base)))
        cases.append(case(f"subscriptions_{clean}", {"base": base}, {
            "subscriptions": zigbee2mqtt.subscriptions(base),
            "command_subscriptions": commands.command_subscriptions(base),
            "network_map_request": zigbee2mqtt.request_topic(base),
            "health_request": zigbee2mqtt.health_request_topic(base),
            "health_response": zigbee2mqtt.health_response_topic(base),
        }))
    cases.append(case("trim_foreign_base", {"topic": "other/sensor-a", "base": "zigbee2mqtt"},
                      zigbee2mqtt.trim("other/sensor-a", "zigbee2mqtt")))
    for payload in ("online", "offline", '{"state": "online"}', '{"state": "offline"}', "?"):
        cases.append(case(f"bridge_state_{payload}", {"payload": payload},
                          {"reachable": zigbee2mqtt.bridge_reachable(payload.encode())}))
    for prefix in ("", "second-"):
        cases.append(case(f"device_id_{prefix or 'plain'}", {"prefix": prefix, "name": "Sensor-A"},
                          {"id": zigbee2mqtt.namespaced_device_id(prefix, "Sensor-A")}))
    return cases


def _discovery() -> list[dict[str, Any]]:
    cases = []
    for prefix in ("thermoctl", "home/second"):
        zone: dict[str, Any] = {"zone_id": 1, "zone_name": "Living room", "prefix": prefix}
        calls: list[tuple[str, dict[str, Any]]] = [
            (name, dict(zone)) for name in (
                "zone_discovery", "boost_discovery", "cancel_override_discovery",
                "override_active_discovery", "window_temperature_detected_discovery",
                "fault_notice_discovery", "window_alarm_discovery")
        ]
        calls += [
            ("timestamp_discovery", {**zone, "kind": "last_switch", "label": "Last switch"}),
            ("mode_discovery", {**zone, "mode_id": 3, "mode_name": "Night"}),
            ("parameter_discovery", {**zone, "name": "hysteresis_k", "label": "Hysteresis",
                                     "minimum": D("0.1"), "maximum": D("5.0"), "step": D("0.1"),
                                     "unit": "K"}),
            ("armed_discovery", {"prefix": prefix}),
            ("outdoor_discovery", {"prefix": prefix}),
        ]
        for name, arguments in calls:
            message = getattr(publication, name)(**arguments)
            cases.append(case(f"{name}_{prefix}", {"function": name, **arguments}, message))
    return cases


def build() -> dict[str, str]:
    return {
        **case_file("mqtt/commands.json", [FOLDER + "commands.py"], _commands()),
        **case_file("mqtt/topics.json", [FOLDER + "zigbee2mqtt.py", FOLDER + "commands.py"],
                    _topics()),
        **case_file("mqtt/discovery.json", [FOLDER + "publication.py"], _discovery()),
    }
