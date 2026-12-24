"""The control cycle in Python and in Rust on two copies of one randomly built installation.

    python crates/app/tests/cases/cycle.py --rust target/release/examples/cycle_once \
        --scenarios 40 [--url mysql+pymysql://root:pruefen@127.0.0.1:3306/thermoctl_app]

Each cycle is followed by the publication cycle in the same transaction, as in the shadow loop.
After every step the published messages and every table of both copies are compared.
"""

# Seeded test data and a test program of our own: no secrets, no outside input.
# ruff: noqa: S311, S603, S608

import argparse
import asyncio
import collections
import json
import os
import random
import subprocess
import sys
import tempfile
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path

from sqlalchemy import select, text
from sqlalchemy.orm import Session

os.environ.update(THERMOCTL_INSTANCE_ID="diff", THERMOCTL_SECRET_KEY="x" * 48,
                  THERMOCTL_DATABASE_URL="sqlite://", THERMOCTL_ENV_FILE="")
sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "db" / "tests"))
from mixed import CLASSES, TABLES, canonical, engine_for, key_of  # noqa: E402

from thermoctl import app as python_app  # noqa: E402
from thermoctl import audit  # noqa: E402
from thermoctl.config import get_settings  # noqa: E402
from thermoctl.db.engine import session_factory, session_scope  # noqa: E402
from thermoctl.db.models.control_probe import ControlProbe  # noqa: E402
from thermoctl.db.models.device import (  # noqa: E402  # noqa: E402
    ControllerBinding,
    ControllerChannel,
    Device,
    DeviceCapabilityLink,
    DeviceProperty,
    ZoneDevice,
    ZoneTemperatureSource,
)
from thermoctl.db.models.integration_function import (  # noqa: E402
    IntegrationFunction,
    IntegrationFunctionZone,
)
from thermoctl.db.models.lookup import (  # noqa: E402  # noqa: E402
    ActorSource,
    ChannelKind,
    CommandOutcome,
    ControllerCommand,
    DeviceCapability,
    DeviceRole,
    Integration,
    OperatingMode,
)
from thermoctl.db.models.measurement import Measurement  # noqa: E402
from thermoctl.db.models.operations import Setting  # noqa: E402
from thermoctl.db.models.override import ZoneOverride  # noqa: E402
from thermoctl.db.models.schedule import SchedulePoint  # noqa: E402
from thermoctl.db.models.sensor_failure import (  # noqa: E402
    ActuatorEmergencyState,
    SensorFailureEpisode,
)
from thermoctl.db.models.state import DeviceCommand, PiManualRequest  # noqa: E402
from thermoctl.db.models.vacation import Vacation  # noqa: E402
from thermoctl.db.models.zone import SetpointMode, Zone, ZoneSetpoint  # noqa: E402
from thermoctl.domain import schedule as python_schedule  # noqa: E402
from thermoctl.domain.zone_settings import PARAMETERS  # noqa: E402
from thermoctl.integrations.forecast import HourlyForecast  # noqa: E402
from thermoctl.services import fault_dispatch, publishing, shadow_run  # noqa: E402
from thermoctl.services.ingest import advance_zone_state, process_message  # noqa: E402

# Rows the migrations create; everything else is emptied between scenarios.
KEPT = {
    "actor_source", "alembic_version", "channel_kind", "cluster_claim", "command_outcome",
    "controller_command", "device_capability", "device_role", "integration", "operating_mode",
    "permission", "schema_rollback_compatibility", "sensor_status", "sensor_failure_profile",
    "sensor_failure_curve_point",
}
# Written from the wall clock by both sides.
CLOCKED = {("audit_event", "occurred_at"), ("zone", "updated_at"), ("zone", "created_at"),
           ("setting", "updated_at"), ("change_log", "occurred_at"),
           ("zone_override", "created_at"), ("vacation", "created_at")}
# Lines of the Rust process that show a path was taken.
EVENTS = ("Tastendruck ausgeführt", "Tastendruck in gesperrter Zone verworfen",
          "Tastendruck mit unzulässigem Sollwert verworfen",
          "Zigbee-Gerät umbenannt", "Befristeter Sollwert gesetzt", "Nächste Schaltung vorgezogen",
          "Wert aus Bediengeraetekanal abgewiesen", "Befehl abgelehnt", "Aktor geschaltet",
          "Selbstregelndes Ventil gestellt")
PARAMETER_NAMES = [p.name for p in PARAMETERS]
COUNTED = ("shadow_decision", "sensor_failure_episode", "actuator_decision", "device_command",
           "audit_event")


def number(rng, low, high, places):
    return Decimal(rng.randint(int(low * 10**places), int(high * 10**places))).scaleb(-places)


def by_code(session, model):
    return {row.code: row.id for row in session.scalars(select(model))}


class World:
    """One installation; the same seed builds the same rows in both databases."""

    def __init__(self, session, seed, start):
        rng = random.Random(seed)
        self.capability = by_code(session, DeviceCapability)
        self.role = by_code(session, DeviceRole)
        self.mode = by_code(session, OperatingMode)
        self.source = by_code(session, ActorSource)
        self.outcome = by_code(session, CommandOutcome)
        zigbee = by_code(session, Integration)["zigbee2mqtt"]
        modes = []
        for index, code in enumerate(("frost", "comfort", "eco")):
            row = SetpointMode(code=code, name=code.title(), sort_order=index,
                               is_builtin=index == 0)
            session.add(row)
            session.flush()
            modes.append(row.id)
        self.modes = modes

        def device(name, *capabilities):
            row = Device(integration_id=zigbee, external_id=name, display_name=name.title())
            session.add(row)
            session.flush()
            for capability in capabilities:
                session.add(
                    DeviceCapabilityLink(
                        device_id=row.id, capability_id=self.capability[capability]
                    )
                )
            return row.id

        self.sensors = [device(f"sensor{i}", "temperature") for i in range(4)]
        self.outdoor = device("outdoor", "temperature")
        self.switches = [device(f"switch{i}", "switch") for i in range(3)]
        self.valves = [device(f"valve{i}", "thermostat", "temperature") for i in range(3)]
        self.contacts = [device(f"contact{i}", "contact") for i in range(2)]

        setting = Setting(
            id=1,
            frost_protection_mode_id=modes[0],
            timezone=rng.choice(["Europe/Berlin", "UTC", "America/New_York"]),
            control_armed=rng.random() < 0.5,
            shadow_interval_seconds=rng.choice([30, 60, 300]),
            default_sensor_timeout_seconds=rng.choice([300, 1800]),
            default_min_on_seconds=rng.choice([0, 60, 600]),
            default_min_off_seconds=rng.choice([0, 60, 600]),
            default_hysteresis_k=number(rng, 0.1, 1.0, 2),
            default_window_resume_delay_seconds=rng.choice([0, 120, 900]),
            stuck_reading_hours=rng.choice([1, 3]),
            outdoor_temperature_source_device_id=(
                self.outdoor if rng.random() < 0.7 else None
            ),
            window_alarm_open_minutes=rng.choice([5, 30]),
            window_temp_drop_window_minutes=rng.choice([10, 15]),
            window_temp_drop_threshold_k=number(rng, 0.3, 1.5, 1),
            window_temp_drop_heating_off_minutes=rng.choice([0, 30]),
            window_temp_drop_max_suspected_minutes=rng.choice([20, 120]),
            window_temp_drop_silence_minutes=rng.choice([10, 60]),
            solar_setback_lookahead_hours=3,
        )
        session.add(setting)
        session.flush()

        self.zones = []
        for index in range(rng.randint(1, 3)):
            zone = Zone(
                name=f"z{index}",
                display_name=f"Raum {index}",
                operating_mode_id=self.mode[rng.choice(["auto"] * 6 + ["manual", "off"])],
                created_at=start - timedelta(days=rng.choice([1, 40, 400])),
                sensor_failure_enabled=rng.random() < 0.8,
                window_temp_drop_detection_enabled=rng.random() < 0.5,
                solar_gain_factor=rng.choice([Decimal("0"), Decimal("0.50"), Decimal("1.00")]),
                valve_protection_enabled=rng.random() < 0.5,
                valve_protection_interval_days=rng.choice([1, 30]),
                valve_protection_duration_minutes=rng.choice([1, 10]),
                pi_enabled=rng.random() < 0.5,
                pi_gain_per_k=Decimal(rng.randint(2, 40)) * Decimal("0.05"),
                pi_integral_time_minutes=rng.choice([60, 180]),
                pi_min_on_seconds=rng.choice([60, 300]),
                pi_min_off_seconds=rng.choice([60, 300]),
                pi_surplus_decay_factor=rng.choice([Decimal("1.00"), Decimal("0.50")]),
                pi_integral_separation_k=rng.choice([Decimal("0"), Decimal("1.50")]),
                pi_feedforward_enabled=rng.random() < 0.5,
                pi_pulse_guard_enabled=rng.random() < 0.5,
                temperature_offset_k=rng.choice([None, Decimal("-0.50"), Decimal("0.75")]),
                hysteresis_k=rng.choice([None, Decimal("0.5000")]),
                sensor_timeout_seconds=rng.choice([None, 300]),
            )
            session.add(zone)
            session.flush()
            for mode_id in modes:
                if rng.random() < 0.9:
                    session.add(
                        ZoneSetpoint(
                            zone_id=zone.id,
                            setpoint_mode_id=mode_id,
                            temperature_c=number(rng, 5, 24, 1),
                        )
                    )
            minutes = sorted(rng.sample(range(0, 1440, 15), rng.randint(0, 4)))
            for weekday in range(1, 8):
                for minute in minutes:
                    session.add(
                        SchedulePoint(
                            zone_id=zone.id,
                            weekday=weekday,
                            minute_of_day=minute,
                            setpoint_mode_id=rng.choice(modes),
                        )
                    )
            sources = rng.sample(self.sensors, rng.choice([0, 1, 1, 1, 2, 3]))
            for order, device_id in enumerate(sources):
                session.add(
                    ZoneTemperatureSource(zone_id=zone.id, device_id=device_id, sort_order=order)
                )
            kind = rng.choice(["switch", "switch", "valve", "both", "none"])
            actuators = []
            if kind in ("switch", "both"):
                actuators.append((self.switches[index], "controlled"))
            if kind in ("valve", "both"):
                actuators.append(
                    (self.valves[index], rng.choice(["controlled", "self_regulating",
                                                     "reading_only"]))
                )
            for device_id, thermostat_mode in actuators:
                session.add(
                    ZoneDevice(
                        zone_id=zone.id,
                        device_id=device_id,
                        device_role_id=self.role["actuator"],
                        thermostat_mode=thermostat_mode,
                        temperature_backup_offset_k=number(rng, -2, 2, 2),
                    )
                )
            contact = None
            if index < len(self.contacts) and rng.random() < 0.35:
                contact = self.contacts[index]
                session.add(
                    ZoneDevice(
                        zone_id=zone.id,
                        device_id=contact,
                        device_role_id=self.role["window_contact"],
                    )
                )
            session.flush()
            self.zones.append(
                {"id": zone.id, "sources": sources, "actuators": actuators, "contact": contact}
            )
        self.equip(session, rng, device)

    def equip(self, session, rng, device):
        """Fields of the valves, a wall panel and a display with their channels."""

        def field(device_id, name, value_type="numeric", writable=True, **more):
            row = DeviceProperty(device_id=device_id, name=name, value_type=value_type,
                                 is_readable=True, is_writable=writable, **more)
            session.add(row)
            session.flush()
            return row.id

        for device_id in self.valves:
            if rng.random() < 0.9:
                field(device_id, "occupied_heating_setpoint",
                      min_value=Decimal(rng.choice([5, 12])),
                      max_value=Decimal(rng.choice([23, 30])))
            if rng.random() < 0.5:
                field(device_id, rng.choice(["remote_temperature",
                                             "external_temperature_input"]),
                      min_value=Decimal(0), max_value=Decimal(rng.choice([21, 40])))
            if rng.random() < 0.6:
                field(device_id, "operating_mode", "enum",
                      last_value_text=rng.choice([None, "schedule", "manual"]))
            if rng.random() < 0.3:
                field(device_id, "system_mode", "enum")
        self.panel = device("panel")
        self.display = device("display", "temperature")
        for device_id in (self.panel, self.display):
            field(device_id, "external_temperature", unit="°C")
            field(device_id, "external_humidity", unit="%")
            field(device_id, "remote_temperature", unit="°C")
            field(device_id, "remote_humidity", unit="%")
            if rng.random() < 0.7:
                field(device_id, "remote_sensors_state", "enum")
        session.add(ZoneDevice(zone_id=self.zones[0]["id"], device_id=self.panel,
                               device_role_id=self.role["controller"]))
        kinds = by_code(session, ChannelKind)
        targets = [self.panel, self.display, self.switches[0], self.valves[0]]
        for device_id in targets:
            for name in ("external_temperature", "external_humidity", "remote_temperature",
                         "remote_humidity", "occupied_heating_setpoint"):
                if rng.random() > 0.3:
                    continue
                kind = rng.choice(["fixed", "zone_temperature", "zone_setpoint",
                                   "sensor_temperature", "sensor_humidity"])
                row = ControllerChannel(device_id=device_id, property_name=name,
                                        direction="write", kind_id=kinds[kind])
                if kind == "fixed":
                    if rng.random() < 0.5:
                        row.fixed_number = number(rng, 10, 30, 2)
                    else:
                        row.fixed_text = "comfort"
                elif kind.startswith("sensor"):
                    row.source_device_id = rng.choice(self.sensors)
                else:
                    row.zone_id = rng.choice(self.zones)["id"]
                session.add(row)
        # Buttons and a dial on the panel and on a second remote.
        self.remote = device("remote")
        for device_id in (self.panel, self.remote):
            field(device_id, "action", "enum", writable=False)
            field(device_id, "dial", unit="°C")
            field(device_id, "mode_wish", "enum")
        for zone in self.zones:
            if rng.random() < 0.7:
                session.add(ZoneDevice(zone_id=zone["id"], device_id=self.remote,
                                       device_role_id=self.role["controller"]))
        commands = [row.id for row in session.scalars(select(ControllerCommand))]
        for device_id in (self.panel, self.remote):
            for action in ("up", "down", "boost", "off", "auto"):
                if rng.random() < 0.7:
                    session.add(ControllerBinding(
                        device_id=device_id, action_code=action,
                        command_id=rng.choice(commands),
                        step_k=rng.choice([None, Decimal("0.5"), Decimal("2.0"), Decimal("40.0")])))
            for name, kind in (("dial", "zone_setpoint"), ("mode_wish", "operating_mode")):
                if rng.random() < 0.6:
                    session.add(ControllerChannel(
                        device_id=device_id, property_name=name, direction="read",
                        kind_id=kinds[kind], zone_id=rng.choice(self.zones)["id"]))
        self.names = {row.id: row.external_id for row in session.scalars(select(Device))}
        for zone in self.zones:
            for function in ("thermostat", "window_contact", "boost", "temperature"):
                if rng.random() < 0.15:
                    session.add(IntegrationFunctionZone(
                        integration="matter", function=function, zone_id=zone["id"],
                        enabled=rng.random() < 0.5))
        for function in ("thermostat", "armed", "outdoor_temperature", "boost"):
            if rng.random() < 0.2:
                session.add(IntegrationFunction(integration="matter", function=function,
                                                enabled=rng.random() < 0.5))
        session.flush()


class Run:
    """The random history of one scenario; `apply` writes the same rows into both databases."""

    def __init__(self, seed):
        self.rng = random.Random(seed * 7 + 1)
        self.levels = {}
        self.silent = set()

    def mutations(self, world, now):
        rng = self.rng
        ops = []
        for device_id in world.sensors + world.valves + [world.outdoor]:
            if rng.random() < 0.05:
                self.silent.symmetric_difference_update({device_id})
            if device_id in self.silent:
                continue
            level = self.levels.setdefault(device_id, number(rng, 15, 23, 2))
            if rng.random() < 0.5:
                level += number(rng, -0.4, 0.4, 2)
            if rng.random() < 0.05:
                level -= number(rng, 1, 3, 2)
            self.levels[device_id] = level
            if rng.random() < 0.8:
                at = now - timedelta(seconds=rng.randint(-20, 90), microseconds=rng.randint(0, 9)
                                     * 100000)
                value = None if rng.random() < 0.02 else level
                ops.append(("measurement", device_id, "temperature", at, value,
                            None if value is not None else "unavailable"))
        for device_id in world.contacts:
            if rng.random() < 0.4:
                state = rng.choice(["true", "true", "false", "unknown"])
                ops.append(("measurement", device_id, "contact", now, None, state))
        for zone in world.zones:
            if rng.random() < 0.05:
                ops.append(("mode", zone["id"], rng.choice(["auto", "manual", "off"])))
            if rng.random() < 0.06:
                ops.append(
                    ("override", zone["id"], now, rng.choice([None, now + timedelta(hours=1)]),
                     number(rng, 10, 24, 1))
                )
            if rng.random() < 0.04:
                ops.append(("cancel", zone["id"], now))
            if rng.random() < 0.06:
                ops.append(("pi", zone["id"], rng.choice(["manuell_gesetzt", "manuell_reset"]),
                            number(rng, 0, 1, 6), now))
            for device_id, _ in zone["actuators"]:
                if rng.random() < 0.15:
                    command = "switch" if device_id in world.switches else "setpoint"
                    payload = (
                        rng.choice(['{"state": "ON"}', '{"state": "OFF"}', "{}"])
                        if command == "switch"
                        else rng.choice(['{"occupied_heating_setpoint": 21.0}',
                                         '{"remote_temperature": 19.5}'])
                    )
                    ops.append(("command", zone["id"], device_id, command, payload,
                                rng.choice(["executed", "suppressed", "failed"]), now))
                if rng.random() < 0.3:
                    ops.append(("relay", zone["id"], device_id, rng.choice([True, False, None])))
        for zone in world.zones:
            for device_id, _ in zone["actuators"]:
                if device_id in world.switches and rng.random() < 0.03:
                    ops.append(("probe", zone["id"], device_id, now))
        for device_id in (world.panel, world.display):
            if rng.random() < 0.1:
                ops.append(("echo", device_id, rng.choice(["remote_temperature",
                                                           "remote_humidity"]),
                            number(rng, 15, 25, 2), now))
        if rng.random() < 0.02:
            ops.append(("delete_zone", rng.randint(50, 60)))
        if rng.random() < 0.02:
            ops.append(("vacation", now, now + timedelta(days=1), number(rng, 8, 18, 1)))
        if rng.random() < 0.03:
            ops.append(("armed", rng.random() < 0.5))
        if rng.random() < 0.1:
            ops.append(("delivered",))
        if rng.random() < 0.02:
            ops.append(("notify", rng.choice(["notify_sensor_faults", "notify_stuck_sensor",
                                              "notify_window_alarm"]), rng.random() < 0.5))
        if rng.random() < 0.02:
            ops.append(("zone_notify", rng.choice(world.zones)["id"], rng.random() < 0.5))
        if rng.random() < 0.02:
            ops.append(("failure", rng.choice(world.zones)["id"], rng.random() < 0.5))
        return ops


BASE = "zigbee2mqtt"


class Traffic:
    """The messages of one step: state reports, device lists and commands."""

    def __init__(self, seed):
        self.rng = random.Random(seed * 17 + 3)
        self.names = None
        self.addresses = {}

    def stamp(self, now):
        rng = self.rng
        at = now - timedelta(seconds=rng.choice([0, 1, 30, -10, -900]))
        return rng.choice([at.isoformat() + "Z", at.isoformat() + "+00:00", at.isoformat(), 5])

    def state(self, world, now):
        rng = self.rng
        device_id = rng.choice(sorted(self.names))
        body = {}
        if rng.random() < 0.4:
            body["last_seen"] = self.stamp(now)
        choices = [
            ("temperature", lambda: float(number(rng, 14, 24, rng.choice([1, 2, 4])))),
            ("humidity", lambda: rng.randint(30, 70)),
            ("battery", lambda: rng.choice([100, 55.5, None, "low"])),
            ("linkquality", lambda: rng.choice([12, 200.9])),
            ("contact", lambda: rng.choice([True, False])),
            ("state", lambda: rng.choice(["ON", "OFF"])),
            ("occupied_heating_setpoint", lambda: rng.choice([20, 21.5])),
            ("operating_mode", lambda: rng.choice(["schedule", "manual", "x" * 200])),
            ("remote_temperature", lambda: float(number(rng, 15, 25, 2))),
            ("unknown_field", lambda: {"a": 1}),
            ("external_humidity", lambda: rng.choice([None, 40, True])),
            ("state", lambda: rng.choice([None, ["ON"], {"a": 1}])),
            ("operating_mode", lambda: rng.choice([None, [], {"a": None}])),
        ]
        for name, value in rng.sample(choices, rng.randint(1, 5)):
            body[name] = value()
        if device_id in (world.panel, world.remote):
            if rng.random() < 0.6:
                body["action"] = rng.choice(["up", "down", "boost", "off", "auto", "hold", ""])
            if rng.random() < 0.4:
                body["dial"] = rng.choice([19, 21.5, 22.25, 99, "20.5"])
            if rng.random() < 0.2:
                body["mode_wish"] = rng.choice(["auto", "off", "manual", "party"])
        return [f"{BASE}/{self.names[device_id]}", json.dumps(body)]

    def device_list(self, world):
        rng = self.rng
        entries = [{"type": "Coordinator", "friendly_name": "Coordinator"}]
        renamed = dict(self.names)
        if rng.random() < 0.5:
            device_id = rng.choice(sorted(renamed))
            renamed[device_id] = rng.choice([
                f"renamed{rng.randint(0, 9)}", self.names[rng.choice(sorted(self.names))],
                world.names[device_id]])
        self.names = renamed
        for device_id, name in sorted(renamed.items()):
            if rng.random() < 0.6:
                continue
            exposes = []
            if rng.random() < 0.7:
                exposes.append({"type": "numeric", "name": "temperature",
                                "property": "temperature", "access": 1, "unit": "°C"})
            if device_id in world.switches:
                exposes.append({"type": "switch", "features": [
                    {"type": "binary", "name": "state", "property": "state", "access": 7,
                     "value_on": "ON", "value_off": "OFF"}]})
            if device_id in world.valves:
                exposes.append({"type": "climate", "features": [
                    {"type": "numeric", "name": "occupied_heating_setpoint",
                     "property": "occupied_heating_setpoint", "access": 7,
                     "value_min": 5, "value_max": 30, "unit": "°C"},
                    {"type": "enum", "name": "system_mode", "property": "system_mode",
                     "access": 7, "values": ["off", "heat"]}]})
            if device_id in (world.panel, world.remote):
                exposes.append({"type": "enum", "name": "action", "property": "action",
                                "access": 1, "values": ["up", "down"]})
                exposes.append({"type": "numeric", "name": "dial", "property": "dial",
                                "access": 7, "unit": "°C"})
                exposes.append({"type": "enum", "name": "mode_wish", "property": "mode_wish",
                                "access": 7, "values": ["auto", "off"]})
            address = self.addresses.setdefault(device_id, f"0x{device_id:016x}")
            if rng.random() < 0.05:
                address = self.addresses[device_id] = f"0x{rng.randint(1, 1 << 40):016x}"
            entry = {"friendly_name": name, "definition": {"model": "m", "exposes": exposes}}
            if rng.random() < 0.95:
                entry["ieee_address"] = address
            entries.append(entry)
        return [f"{BASE}/bridge/devices", json.dumps(entries)]

    def command(self, world):
        rng = self.rng
        zone = rng.choice([z["id"] for z in world.zones] + [999])
        mode = rng.choice(world.modes)
        kind, payload = rng.choice([
            ("setpoint", rng.choice(["21", "19.5", "40", "20.55", "abc", "-20", "0"])),
            ("temporary_setpoint", rng.choice(["22", "18.5", "99"])),
            ("operating_mode", rng.choice(["auto", "manual", "off", "party"])),
            ("boost", "PRESS"),
            ("cancel_override", "PRESS"),
            (f"mode/{mode}", rng.choice(["17", "23.5", "0"])),
            (f"parameter/{rng.choice(PARAMETER_NAMES)}",
             rng.choice(["0", "1", "0.5", "60", "300", "0.05", "2", "0.0001", "0.00001",
                         "7200", "90", "-1", "100000", "true", "ON"])),
        ])
        return [f"thermoctl/zones/{zone}/command/{kind}", payload]

    def messages(self, world, now):
        rng = self.rng
        if self.names is None:
            self.names = dict(world.names)
        result = []
        for _ in range(rng.choice([0, 0, 1, 1, 2, 4])):
            what = rng.random()
            if what < 0.5:
                result.append(self.state(world, now))
            elif what < 0.6:
                result.append(self.device_list(world))
            elif what < 0.65:
                name = rng.choice(sorted(self.names.values()) + ["newcomer"])
                result.append([f"{BASE}/{name}/availability",
                               rng.choice(['{"state":"online"}', '{"state":"offline"}', "{}"])])
            else:
                result.append(self.command(world))
        return result


def python_receive(factory, topic, payload, now):
    """One message in its own session, as `app._process_mqtt_message`; False: dropped."""
    python_app.utcnow = python_schedule.utcnow = lambda: now
    try:
        with session_scope(factory) as session:
            if topic.startswith("thermoctl/"):
                python_app._execute_command(session, topic, payload.encode(), get_settings())
            else:
                process_message(session, topic, payload.encode(), base=BASE, received_at=now)
    except Exception:  # noqa: BLE001 -- the MQTT client logs and goes on
        return False
    return True


def apply(session, world, ops):
    def gone(device_id):
        # A device list may have merged the row away.
        return session.get(Device, device_id) is None

    for op, *args in ops:
        if op == "measurement" and gone(args[0]) or op in ("command", "probe") and gone(args[1]):
            continue
        if op == "measurement":
            device_id, capability, at, value, word = args
            session.add(
                Measurement(
                    device_id=device_id,
                    capability_id=world.capability[capability],
                    measured_at=at,
                    received_at=at,
                    value_numeric=value,
                    value_text=word,
                )
            )
        elif op == "mode":
            zone = session.get(Zone, args[0])
            zone.operating_mode_id = world.mode[args[1]]
        elif op == "override":
            zone_id, starts, ends, temperature = args
            session.add(
                ZoneOverride(
                    zone_id=zone_id, starts_at=starts, ends_at=ends, temperature_c=temperature,
                    source_id=world.source["web"],
                )
            )
        elif op == "cancel":
            zone_id, at = args
            for row in session.scalars(
                select(ZoneOverride).where(ZoneOverride.zone_id == zone_id,
                                           ZoneOverride.cancelled_at.is_(None))
            ):
                row.cancelled_at = at
        elif op == "pi":
            zone_id, reason, value, at = args
            session.add(
                PiManualRequest(zone_id=zone_id, reason=reason, integral=value, requested_at=at)
            )
        elif op == "command":
            zone_id, device_id, command, payload, outcome, at = args
            session.add(
                DeviceCommand(
                    sent_at=at, source_id=world.source["system"], zone_id=zone_id,
                    zone_name="Raum", device_id=device_id, device_name="d", command=command,
                    payload=payload, outcome_id=world.outcome[outcome],
                )
            )
        elif op == "relay":
            zone_id, device_id, state = args
            assignment = session.scalar(
                select(ZoneDevice.id).where(ZoneDevice.zone_id == zone_id,
                                            ZoneDevice.device_id == device_id)
            )
            row = session.get(ActuatorEmergencyState, assignment)
            if row is not None:
                row.last_successful_command_state = state
        elif op == "probe":
            zone_id, device_id, at = args
            session.add(ControlProbe(zone_id=zone_id, device_id=device_id, started_at=at,
                                     ends_at=at + timedelta(minutes=2), person="p" * 90,
                                     grant_id="g"))
        elif op == "echo":
            device_id, name, value, at = args
            row = session.scalar(select(DeviceProperty).where(
                DeviceProperty.device_id == device_id, DeviceProperty.name == name))
            if row is not None:  # a device list may have redescribed the device
                row.last_value_number, row.last_value_at = value, at
        elif op == "delete_zone":
            audit.record(session, source="web", action="delete", object_type="zone",
                         object_id=str(args[0]), summary="weg")
        elif op == "vacation":
            starts, ends, temperature = args
            session.add(
                Vacation(starts_at=starts, ends_at=ends, setback_temperature_c=temperature,
                         source_id=world.source["web"])
            )
        elif op == "armed":
            session.get(Setting, 1).control_armed = args[0]
        elif op == "delivered":
            for row in session.scalars(select(SensorFailureEpisode)):
                row.notification_state = {
                    "melden_laeuft": "gemeldet",
                    "entwarnung_laeuft": "entwarnung_gesendet",
                }.get(row.notification_state, row.notification_state)
        elif op == "notify":
            setattr(session.get(Setting, 1), args[0], args[1])
        elif op == "zone_notify":
            session.get(Zone, args[0]).fault_notifications_enabled = args[1]
        elif op == "failure":
            session.get(Zone, args[0]).sensor_failure_enabled = args[1]
        session.flush()


def forecast_for(rng, now):
    if rng.random() < 0.6:
        return None
    start = now.replace(minute=0, second=0, microsecond=0)
    return [
        (start + timedelta(hours=i), rng.choice([None, Decimal("0"), Decimal("500")]))
        for i in range(-1, 5)
    ]


def empty(engine):
    with engine.begin() as connection:
        if engine.dialect.name != "sqlite":
            connection.exec_driver_sql("SET FOREIGN_KEY_CHECKS=0")
        for table in reversed(TABLES):
            if table.name not in KEPT:
                connection.execute(table.delete())
                if engine.dialect.name != "sqlite":
                    connection.exec_driver_sql(f"ALTER TABLE `{table.name}` AUTO_INCREMENT = 1")
        if engine.dialect.name == "sqlite":
            connection.execute(
                text("DELETE FROM sqlite_sequence WHERE name NOT IN "
                     f"({','.join(repr(t) for t in KEPT)})")
            )
        connection.execute(text(
            "UPDATE cluster_claim SET holder_id='diff', expires_at='2100-01-01 00:00:00'"))
        if engine.dialect.name != "sqlite":
            connection.exec_driver_sql("SET FOREIGN_KEY_CHECKS=1")


def dump(engine):
    out = {}
    with Session(engine) as session:
        for table in TABLES:
            order = [table.c[name] for name in key_of(table)]
            cls = CLASSES.get(table.name)
            if cls is None:
                rows = [dict(r._mapping) for r in
                        session.execute(table.select().order_by(*order))]
            else:
                rows = [
                    {c.name: getattr(obj, c.key) for c in table.columns}
                    for obj in session.scalars(select(cls).order_by(*order)).unique()
                ]
            out[table.name] = [
                {k: canonical(v) for k, v in row.items() if (table.name, k) not in CLOCKED}
                for row in rows
            ]
    return out


def difference(python, rust):
    for name, rows in python.items():
        other = rust[name]
        for index in range(max(len(rows), len(other))):
            a = rows[index] if index < len(rows) else None
            b = other[index] if index < len(other) else None
            if a != b:
                if a is None or b is None:
                    return f"{name}[{index}]: python={a} rust={b}"
                keys = {k: (a[k], b[k]) for k in a if a[k] != b[k]}
                return f"{name}[{index}] id={a.get('id', a.get('zone_id'))}: {keys}"
    return None


def migrate(url):
    env = {k: v for k, v in os.environ.items() if not k.startswith("THERMOCTL_")}
    env |= {"THERMOCTL_DATABASE_URL": url, "THERMOCTL_SECRET_KEY": "x" * 48,
            "THERMOCTL_ENV_FILE": ""}
    done = subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"], env=env,
                          cwd=Path(__file__).resolve().parents[5],
                          capture_output=True, text=True)
    if done.returncode:
        raise RuntimeError(done.stderr[-3000:])


def urls(arguments, directory):
    if not arguments.url:
        paths = [Path(directory) / name for name in ("python.db", "rust.db")]
        migrate(f"sqlite:///{paths[0]}")
        paths[1].write_bytes(paths[0].read_bytes())
        return [f"sqlite:///{p}" for p in paths]
    server, name = arguments.url.rsplit("/", 1)
    admin = engine_for(f"{server}/mysql")
    result = []
    for suffix in ("py", "rs"):
        with admin.begin() as connection:
            connection.exec_driver_sql(f"DROP DATABASE IF EXISTS {name}_{suffix}")
            connection.exec_driver_sql(f"CREATE DATABASE {name}_{suffix}")
        result.append(f"{server}/{name}_{suffix}")
        migrate(result[-1])
    admin.dispose()
    return result


class Client:
    """Takes every message."""

    def __init__(self):
        self.sent = []

    async def publishing(self, topic, payload, *, switches, retained=False):
        self.sent.append([topic, payload, switches, retained])
        return True


def python_cycle(session, now, forecast):
    """The database part of `shadow_loop.run_cycle`, in its order."""
    setting = session.get(Setting, 1)
    sensors = fault_dispatch._sensor_states(session)
    stuck = fault_dispatch._stuck_states(session)
    advance_zone_state(session, now)
    fault_dispatch._sensor_notices(session, sensors, setting)
    fault_dispatch._stuck_notices(session, stuck, setting)
    fault_dispatch._window_alarm_notices(session, setting)
    shadow_run.cycle(
        session, now,
        None if forecast is None else
        [HourlyForecast(t, None, None, v) for t, v in forecast],
    )
    fault_dispatch._emergency_notices(session, now, setting)
    # No send of this process is running: a pending episode is repeated by both.


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--rust", required=True)
    parser.add_argument("--scenarios", type=int, default=20)
    parser.add_argument("--steps", type=int, default=60)
    parser.add_argument("--first", type=int, default=0)
    parser.add_argument("--url")
    parser.add_argument("--keep", help="directory to leave the SQLite copies in")
    arguments = parser.parse_args()
    cycles = messages = switching = received = dropped = reordered = 0
    seen = collections.Counter()
    totals = dict.fromkeys(COUNTED, 0)
    with tempfile.TemporaryDirectory() as temporary:
        directory = arguments.keep or temporary
        python_url, rust_url = urls(arguments, directory)
        python_engine, rust_engine = engine_for(python_url), engine_for(rust_url)
        factories = [session_factory(python_engine), session_factory(rust_engine)]
        rust = subprocess.Popen(
            [arguments.rust], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
            env={**os.environ, "THERMOCTL_DATABASE_URL": rust_url},
        )
        for seed in range(arguments.first, arguments.first + arguments.scenarios):
            start = datetime(2026, 3, 28, 21, 0) + timedelta(days=random.Random(seed).randint(0, 5)
                                                             * 40)
            worlds = []
            for engine, factory in zip((python_engine, rust_engine), factories, strict=True):
                empty(engine)
                with session_scope(factory) as session:
                    worlds.append(World(session, seed, start))
            run, clock = Run(seed), random.Random(seed * 13)
            published = publishing.PublicationState()
            traffic = Traffic(seed)
            now = start
            for step in range(arguments.steps):
                jump = clock.random()
                if jump < 0.03:
                    now += timedelta(days=clock.randint(1, 3))
                elif jump < 0.06:
                    now -= timedelta(minutes=clock.randint(1, 90))
                elif jump < 0.3:
                    now += timedelta(minutes=clock.randint(5, 90), microseconds=123456)
                else:
                    now += timedelta(seconds=clock.choice([30, 60, 61, 300]))
                ops = run.mutations(worlds[0], now)
                forecast = forecast_for(clock, now)
                for factory, world in zip(factories, worlds, strict=True):
                    with session_scope(factory) as session:
                        apply(session, world, ops)
                messages_in = traffic.messages(worlds[0], now)
                python_dropped = sum(
                    not python_receive(factories[0], topic, payload, now)
                    for topic, payload in messages_in)
                received += len(messages_in)
                dropped += python_dropped
                client = Client()
                with session_scope(factories[0]) as session:
                    python_cycle(session, now, forecast)
                    asyncio.run(publishing.cycle(
                        session, client, published, "thermoctl", now,
                        meross_switching_allowed=True, notices=[]))
                request = {
                    "now": now.strftime("%Y-%m-%dT%H:%M:%S.%fZ"),
                    "reset": step == 0,
                    "messages": messages_in,
                    "forecast": None if forecast is None else [
                        {"time": t.strftime("%Y-%m-%dT%H:%M:%SZ"),
                         "direct_radiation_w_m2": None if v is None else str(v)}
                        for t, v in forecast
                    ],
                }
                rust.stdin.write(json.dumps(request) + "\n")
                rust.stdin.flush()
                # Log lines of the process come first; the answer starts with "@".
                answer = ""
                while not answer.startswith("@"):
                    answer = rust.stdout.readline()
                    for event in EVENTS:
                        if not answer.startswith("@") and event in answer:
                            seen[event] += 1
                    if not answer:
                        sys.exit(f"seed {seed} step {step}: rust ended")
                answer = answer.strip()[1:]
                cycles += 1
                if not answer.startswith("ok "):
                    sys.exit(f"seed {seed} step {step}: rust {answer}")
                rust_dropped, sent = json.loads(answer[3:])
                if rust_dropped != python_dropped:
                    sys.exit(f"seed {seed} step {step} at {now}: dropped python="
                             f"{python_dropped} rust={rust_dropped} of {messages_in}")
                messages += len(sent)
                switching += sum(1 for m in sent if m[2])
                # Python reads the controller channels without ORDER BY; MariaDB then picks
                # the order. Only those values (nothing that switches) may change places.
                if arguments.url and sent != client.sent and sorted(sent) == sorted(client.sent):
                    moved = [a for a, b in zip(client.sent, sent, strict=True) if a != b]
                    if all(m[0].endswith("/set") and not m[2] and not m[3] for m in moved):
                        reordered += len(moved)
                        sent = client.sent
                for index in range(max(len(sent), len(client.sent))):
                    a = client.sent[index] if index < len(client.sent) else None
                    b = sent[index] if index < len(sent) else None
                    if a != b:
                        sys.exit(f"seed {seed} step {step} at {now}: message {index}: "
                                 f"python={a} rust={b}")
                problem = difference(dump(python_engine), dump(rust_engine))
                if problem:
                    sys.exit(f"seed {seed} step {step} at {now}: {problem}")
            final = dump(python_engine)
            counts = {name: len(final[name]) for name in COUNTED}
            for name, count in counts.items():
                totals[name] += count
            print(f"seed {seed} ok {counts}", flush=True)
        rust.stdin.close()
        rust.wait()
    print(f"{arguments.scenarios} scenarios {cycles} cycles identical, "
          f"{messages} messages ({switching} moving something), {received} received "
          f"({dropped} dropped), rows written {totals}, events {dict(seen)}, "
          f"values in another order {reordered}")


if __name__ == "__main__":
    main()
