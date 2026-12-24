# ruff: noqa: E402, S311 -- the environment is set before thermoctl is imported; seeded random cases
"""Random plants run through the real `services/publishing.py`; every cycle is exported with
the database content it saw and everything it sent and stored.

    python tests/cases/publishing.py OUT.json [--scenarios N] [--seed S]

`tests/recorded/publishing.json` is a small run of it; a large one is read with `DEVICES_CASES`.
"""

import argparse
import asyncio
import json
import os
import random
import sys
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[5]
sys.path.insert(0, str(ROOT))
# A name that never resolves; nothing here connects anywhere.
os.environ["THERMOCTL_Z2M_EXTERNAL_HOST"] = "broker.invalid"
os.environ["THERMOCTL_INSTANCE_ID"] = "me"
os.environ["THERMOCTL_DATABASE_URL"] = "sqlite://"
os.environ["THERMOCTL_SECRET_KEY"] = "not-a-secret-" * 4

from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from tests import helpers as h
from thermoctl.config import get_settings
from thermoctl.db.base import Base
from thermoctl.db.models import lookup
from thermoctl.db.models.control_probe import ControlProbe
from thermoctl.db.models.device import (
    ControllerChannel,
    Device,
    DeviceCapabilityLink,
    DeviceProperty,
    DevicePropertyValue,
    ZoneDevice,
)
from thermoctl.db.models.measurement import Measurement
from thermoctl.db.models.operations import AuditEvent, ClusterClaim, Setting
from thermoctl.db.models.sensor_failure import (
    ActuatorDecision,
    ActuatorEmergencyState,
    SensorFailureEpisode,
    SensorFailureProfile,
    ZoneSensorFailureState,
)
from thermoctl.db.models.state import DeviceCommand, ShadowDecision, ZoneState
from thermoctl.db.models.zone import SetpointMode, Zone, ZoneSetpoint
from thermoctl.domain import integration_functions, sensor_failure_policy
from thermoctl.domain.emergency_operation import EMERGENCY_STAGES, STAGE_ERSATZQUELLE
from thermoctl.domain.fault import OK
from thermoctl.domain.fault_notice import FaultNotice
from thermoctl.domain.outdoor import outdoor_reading
from thermoctl.domain.schedule import (
    end_of_next_switch,
    frost_protection_temperature,
    resolved_setpoint,
    running_override,
)
from thermoctl.domain.wall_controller_channels import channel_value
from thermoctl.domain.zone_settings import PARAMETERS, control_parameters
from thermoctl.integrations.meross import MerossError
from thermoctl.services import publishing
from thermoctl.services.meross_session import MerossSessionCache

D = Decimal
START = datetime(2026, 10, 1, 12, 0, 0)
STATUSES = ["ok", "veraltet", "nie_gemeldet", "keine_quelle"]


def t(value):
    if value is None:
        return None
    text = value.isoformat()
    return (text.rstrip("0") if value.microsecond else text) + "Z"


def s(value):
    return None if value is None else str(value)


def seed(session):
    for model, table in [
        (lookup.ActorSource, lookup.ACTOR_SOURCES),
        (lookup.ChannelKind, lookup.CHANNEL_KINDS),
    ]:
        for row in table:
            session.add(model(code=row[0], label=row[1]))
    for code in STATUSES:
        session.add(lookup.SensorStatus(code=code, label=code))
    h.create_all_command_outcomes(session)
    # The migrations seed every lookup row; some rules answer nothing without them.
    for code in ("switch", "thermostat", "setpoint", "valve_position", "temperature", "humidity"):
        h.capability(session, code)
    for code in ("actuator", "controller", "room_sensor"):
        h.role(session, code)
    session.flush()


class Plant:
    def __init__(self, r, session):
        self.r, self.s = r, session
        self.prefix = get_settings().external_zigbee_device_prefix()
        seed(session)
        setting = h.create_settings(session)
        setting.shadow_interval_seconds = r.choice([10, 60, 600])
        setting.default_min_on_seconds = r.choice([10, 300])
        setting.default_min_off_seconds = r.choice([10, 300])
        setting.control_armed = r.random() < 0.75
        session.flush()
        self.setting = setting
        for code in ("komfort", "eco"):
            h.create_mode(session, code, r.choice([code.capitalize(), 'Büro "x"']) + code)
        self.zones = []
        for i in range(r.randint(1, 3)):
            zone = h.create_zone(session, f"raum{i}")
            zone.display_name = r.choice(["Flur", "Bad ö", 'Küche "neu"']) + str(i)
            zone.min_on_seconds = r.choice([None, 10, 120])
            zone.min_off_seconds = r.choice([None, 10, 120])
            zone.sensor_failure_emergency_setpoint_c = r.choice(
                [None, D("18.0"), D("4.0"), D("31.0")]
            )
            zone.fault_notifications_enabled = r.random() < 0.7
            session.flush()
            for mode in session.scalars(select(SetpointMode)):
                if r.random() < 0.6:
                    session.add(
                        ZoneSetpoint(
                            zone_id=zone.id,
                            setpoint_mode_id=mode.id,
                            temperature_c=D(r.randint(10, 62)) / 2,
                        )
                    )
            self.zones.append(zone)
        self.devices = [self.device(i) for i in range(r.randint(2, 6))]
        self.assign()
        self.channels()
        self.failures()
        if r.random() < 0.8:
            session.add(
                ClusterClaim(
                    id=1,
                    holder_id=r.choice(["me", "me", "me", "other"]),
                    expires_at=datetime(2099, 1, 1),
                )
            )
        if r.random() < 0.5:
            setting.outdoor_temperature_source_device_id = r.choice(self.devices).id
        for device in self.devices:
            self.history(device)
        if r.random() < 0.2:
            session.add(
                AuditEvent(
                    source_id=session.scalar(select(lookup.ActorSource.id).limit(1)),
                    action="delete",
                    object_type="zone",
                    object_id="9",
                    summary="x",
                    occurred_at=START,
                )
            )
        session.commit()

    def device(self, i):
        r = self.r
        code = r.choice(["zigbee2mqtt"] * 6 + ["meross"] * 2 + ["matter"])
        external = code == "zigbee2mqtt" and r.random() < 0.2
        external_id = f"dev{i}" if code != "meross" else f"uuid{i}"
        if external:
            external_id = self.prefix + external_id
        elif r.random() < 0.05:
            external_id = "z2m-external/odd" + str(i)
        device = Device(
            integration_id=h.integration(self.s, code).id,
            external_id=external_id,
            display_name=r.choice(["Ventil", "Relais ü", "Knopf"]) + str(i),
            is_external_zigbee=external,
        )
        self.s.add(device)
        self.s.flush()
        kind = r.choice(["trv", "relay", "display", "mixed"])
        caps = {
            "trv": ["thermostat", "temperature"],
            "relay": ["switch"],
            "display": ["temperature"],
            "mixed": r.sample(
                ["switch", "thermostat", "setpoint", "valve_position", "temperature"],
                r.randint(0, 3),
            ),
        }[kind]
        for cap in caps:
            self.s.add(
                DeviceCapabilityLink(
                    device_id=device.id, capability_id=h.capability(self.s, cap).id
                )
            )
        names = [
            "occupied_heating_setpoint",
            "operating_mode",
            "system_mode",
            "remote_temperature",
            "external_temperature_input",
            "remote_sensors_state",
            "remote_humidity",
            "occupancy",
        ]
        for name in names:
            if r.random() > (0.7 if kind == "trv" else 0.35):
                continue
            prop = DeviceProperty(
                device_id=device.id,
                name=name,
                value_type="numeric"
                if "temp" in name or "setpoint" in name or "humid" in name
                else "enum",
                unit=r.choice(
                    {"remote_humidity": ["%", "%", None], "occupancy": [None]}.get(
                        name, ["°C", "°C", None, "%"]
                    )
                ),
                min_value=r.choice([None, D("0"), D("5"), D("21")]),
                max_value=r.choice([None, D("30"), D("19"), D("100")]),
                is_readable=True,
                is_writable=r.random() < 0.85,
            )
            if name.startswith("remote_t") and r.random() < 0.5:
                prop.last_value_number = D(r.choice(["20.5", "20.52", "21.0", "19.0"]))
                prop.last_value_at = START
            if name == "operating_mode" and r.random() < 0.7:
                prop.last_value_text = r.choice(["schedule", "pause", "it's", "manual"])
            self.s.add(prop)
            self.s.flush()
            if name in ("operating_mode", "remote_sensors_state") and r.random() < 0.6:
                values = r.sample(
                    ["schedule", "manual", "pause"]
                    if name == "operating_mode"
                    else ["enable", "disable"],
                    r.randint(1, 2),
                )
                for value in values:
                    self.s.add(DevicePropertyValue(property_id=prop.id, value=value))
        self.s.flush()
        return device

    def assign(self):
        r = self.r
        for device in self.devices:
            if r.random() < 0.9:
                for zone in r.sample(self.zones, 1 if r.random() < 0.9 else len(self.zones)):
                    code = (
                        "actuator" if r.random() < 0.8 else r.choice(["controller", "room_sensor"])
                    )
                    self.s.add(
                        ZoneDevice(
                            zone_id=zone.id,
                            device_id=device.id,
                            device_role_id=h.role(self.s, code).id,
                            sort_order=r.randint(0, 2),
                            thermostat_mode=r.choice(
                                ["controlled", "controlled", "self_regulating", "reading_only"]
                            ),
                        )
                    )
        self.s.flush()

    def channels(self):
        r = self.r
        kinds = {k.code: k.id for k in self.s.scalars(select(lookup.ChannelKind))}
        for device in self.devices:
            props = list(
                self.s.scalars(select(DeviceProperty).where(DeviceProperty.device_id == device.id))
            )
            for prop in props:
                if r.random() > 0.45:
                    continue
                kind = r.choice(
                    [
                        "fixed",
                        "sensor_temperature",
                        "sensor_temperature",
                        "sensor_humidity",
                        "zone_temperature",
                        "zone_setpoint",
                    ]
                )
                channel = ControllerChannel(
                    device_id=device.id,
                    property_name=prop.name,
                    direction="write",
                    kind_id=kinds[kind],
                )
                if kind == "fixed":
                    if r.random() < 0.5:
                        channel.fixed_text = r.choice(["enable", "disable", 'Ü"1'])
                    elif r.random() < 0.8:
                        channel.fixed_number = D(r.choice(["20.5", "1", "-3.25"]))
                elif kind.startswith("sensor"):
                    channel.source_device_id = r.choice(self.devices).id
                else:
                    channel.zone_id = r.choice(self.zones).id
                self.s.add(channel)
        self.s.flush()

    def failures(self):
        r = self.r
        profile = SensorFailureProfile(
            name="p",
            version=r.randint(1, 3),
            fixed_on_seconds=r.choice([0, 20, 600]),
            fixed_off_seconds=r.choice([30, 600]),
            recovery_seconds=60,
            recovery_samples=2,
            warm_restart_hysteresis_k=D("1.00"),
        )
        self.s.add(profile)
        self.s.flush()
        for zone in self.zones:
            if r.random() < 0.5:
                zone.sensor_failure_profile_id = profile.id
            if r.random() > 0.55:
                continue
            episode = SensorFailureEpisode(
                zone_id=zone.id,
                zone_name=zone.display_name,
                started_at=START,
                trigger_kind="wandfuehler",
                profile_version=profile.version,
                fixed_on_seconds=20,
                fixed_off_seconds=30,
                recovery_seconds=60,
                recovery_samples=2,
                warm_restart_hysteresis_k=D("1.00"),
                emergency_setpoint_c=D("18.0"),
                sensor_timeout_seconds=90,
            )
            self.s.add(episode)
            self.s.flush()
            self.s.add(
                ZoneSensorFailureState(
                    zone_id=zone.id,
                    episode_id=episode.id,
                    stage=r.choice(
                        ["notbetrieb", "notbetrieb", "rueckkehrpruefung", "ersatzquelle", "normal"]
                    ),
                )
            )
            for assignment in self.s.scalars(
                select(ZoneDevice).where(ZoneDevice.zone_id == zone.id)
            ):
                if r.random() < 0.95:
                    self.s.add(
                        ActuatorEmergencyState(
                            zone_device_id=assignment.id,
                            episode_id=episode.id,
                            profile_version=profile.version,
                        )
                    )
        self.s.flush()

    def history(self, device):
        r = self.r
        source = self.s.scalar(select(lookup.ActorSource.id).limit(1))
        if r.random() < 0.4:
            outcome = h.command_outcome(self.s, r.choice(["executed", "executed", "failed"]))
            self.s.add(
                DeviceCommand(
                    sent_at=START - timedelta(seconds=r.choice([1, 5, 100, 1000, -50])),
                    source_id=source,
                    zone_name="x",
                    device_id=device.id,
                    device_name="x",
                    command="switch",
                    payload=r.choice(
                        [
                            '{"state": "ON"}',
                            '{"state": "OFF"}',
                            "{}",
                            "no",
                            '{"togglex": {"channel": 0, "onoff": 1}}',
                            '{"togglex": {"channel": 0, "onoff": 0}}',
                        ]
                    ),
                    outcome_id=outcome.id,
                )
            )
        temperature = h.capability(self.s, "temperature")
        humidity = h.capability(self.s, "humidity")
        for capability in (temperature, humidity):
            if r.random() < 0.6:
                self.s.add(
                    Measurement(
                        device_id=device.id,
                        capability_id=capability.id,
                        value_numeric=D(r.choice(["20.5", "21.0", "55", "-4.25"])),
                        measured_at=START - timedelta(seconds=r.choice([10, 100000])),
                        received_at=START,
                    )
                )

    def mutate(self, now):
        r = self.r
        if r.random() < 0.25:
            self.setting.control_armed = not self.setting.control_armed
        claim = self.s.get(ClusterClaim, 1)
        if claim is not None and r.random() < 0.15:
            claim.holder_id = r.choice(["me", "other"])
        for zone in self.zones:
            state = self.s.get(ZoneState, zone.id)
            if state is None and r.random() < 0.7:
                state = ZoneState(
                    zone_id=zone.id,
                    updated_at=now,
                    sensor_status_id=self.s.scalar(
                        select(lookup.SensorStatus.id).where(
                            lookup.SensorStatus.code == r.choice(STATUSES)
                        )
                    ),
                )
                self.s.add(state)
            if state is not None and r.random() < 0.6:
                state.temperature_c = r.choice(
                    [None, D("19.50"), D("20.50"), D("31.00"), D("3.00")]
                )
                state.window_open = r.choice([None, False, True])
                state.window_open_by_temperature = r.random() < 0.2
            if r.random() < 0.6:
                heating = r.random() < 0.5
                self.s.add(
                    ShadowDecision(
                        decided_at=now - timedelta(seconds=r.choice([0, 30])),
                        zone_id=zone.id,
                        would_heat=heating,
                        previous_would_heat=r.choice([None, True, False]),
                        setpoint_reason="r",
                        outcome_code="x",
                        reason=f"Grund {heating}",
                    )
                )
            failure = self.s.get(ZoneSensorFailureState, zone.id)
            if failure is not None and r.random() < 0.3:
                failure.stage = r.choice(
                    ["notbetrieb", "rueckkehrpruefung", "ersatzquelle", "normal"]
                )
        for measurement in self.s.scalars(select(Measurement)):
            if r.random() < 0.2:
                measurement.value_numeric = D(r.choice(["20.5", "22.0"]))
        if r.random() < 0.2:
            assignments = list(self.s.scalars(select(ZoneDevice)))
            if assignments:
                chosen = r.choice(assignments)
                self.s.add(
                    ControlProbe(
                        device_id=chosen.device_id,
                        zone_id=chosen.zone_id,
                        started_at=now - timedelta(seconds=r.choice([0, 100])),
                        ends_at=now + timedelta(seconds=r.choice([30, 200])),
                        person=r.choice(["Ada", "x" * 100]),
                        grant_id="g",
                    )
                )
        self.s.commit()


def device_json(session, device):
    capabilities = sorted(
        session.scalars(
            select(lookup.DeviceCapability.code)
            .join(
                DeviceCapabilityLink,
                DeviceCapabilityLink.capability_id == lookup.DeviceCapability.id,
            )
            .where(DeviceCapabilityLink.device_id == device.id)
        )
    )
    properties = []
    for p in session.scalars(select(DeviceProperty).where(DeviceProperty.device_id == device.id)):
        properties.append(
            {
                "name": p.name,
                "value_type": p.value_type,
                "unit": p.unit,
                "min": s(p.min_value),
                "max": s(p.max_value),
                "readable": p.is_readable,
                "writable": p.is_writable,
                "values": sorted(
                    session.scalars(
                        select(DevicePropertyValue.value).where(
                            DevicePropertyValue.property_id == p.id
                        )
                    )
                ),
                "last_text": p.last_value_text,
                "last_number": s(p.last_value_number),
                "last_at": t(p.last_value_at),
            }
        )
    zones = session.execute(
        select(Zone.id, Zone.display_name)
        .join(ZoneDevice, ZoneDevice.zone_id == Zone.id)
        .join(lookup.DeviceRole, lookup.DeviceRole.id == ZoneDevice.device_role_id)
        .where(ZoneDevice.device_id == device.id, lookup.DeviceRole.code == "actuator")
        .order_by(Zone.display_name, Zone.id)
    ).all()
    controller = session.scalar(
        select(ZoneDevice.id)
        .join(lookup.DeviceRole, lookup.DeviceRole.id == ZoneDevice.device_role_id)
        .where(ZoneDevice.device_id == device.id, lookup.DeviceRole.code == "controller")
        .limit(1)
    )
    return {
        "id": device.id,
        "external_id": device.external_id,
        "is_external": device.is_external_zigbee,
        "name": device.display_name,
        "integration": session.get(lookup.Integration, device.integration_id).code,
        "capabilities": capabilities,
        "properties": properties,
        "actuator_zones": [[z, n] for z, n in zones],
        "is_controller": controller is not None,
    }


ROW_FIELDS = [
    "armed_episode_id",
    "phase",
    "phase_deadline_at",
    "on_seconds",
    "off_seconds",
    "cycle_source",
    "warm_locked",
    "handover_attempted_at",
    "handover_result",
    "handover_previous_operating_mode",
    "restore_attempted_at",
    "restore_result",
    "last_successful_command_state",
    "last_successful_command_at",
]


def row_json(row):
    out = {"zone_device_id": row.zone_device_id, "profile_version": row.profile_version}
    for name in ROW_FIELDS:
        value = getattr(row, name)
        out[name] = t(value) if isinstance(value, datetime) else value
    return out


def probe_json(p):
    return {
        "id": p.id,
        "returned_at": t(p.returned_at),
        "returned_heating": p.returned_heating,
        "outcome": p.switch_outcome,
    }


def world(session, now):
    zones = list(session.scalars(select(Zone).order_by(Zone.id)))
    setting = session.get(Setting, 1)
    views, inputs, actuators, probes = {}, {}, {}, []
    for zone in zones:
        state = session.get(ZoneState, zone.id)
        setpoint = resolved_setpoint(session, zone, now)
        parameters = control_parameters(session, zone)
        views[str(zone.id)] = {
            "temperature_c": s(state.temperature_c) if state else None,
            "sensor_status": None
            if state is None
            else session.get(lookup.SensorStatus, state.sensor_status_id).code,
            "window_open": bool(state and state.window_open),
            "window_open_by_temperature": bool(state and state.window_open_by_temperature),
            "setpoint_c": str(setpoint.temperature_c),
            "setpoint_reason": setpoint.reason,
            "frost_protection_c": str(frost_protection_temperature(session, zone)),
            "next_switch": t(end_of_next_switch(session, zone, now)),
            "override_active": running_override(session, zone, now) is not None,
            "latest_decision": publishing._latest_decision(session, zone.id),
            "last_switch": t(publishing._last_switch(session, zone.id)),
            "mode_setpoints": {
                str(m): str(v)
                for m, v in session.execute(
                    select(ZoneSetpoint.setpoint_mode_id, ZoneSetpoint.temperature_c).where(
                        ZoneSetpoint.zone_id == zone.id
                    )
                )
            },
            "parameters": {
                d.name: publishing._as_text(getattr(parameters, d.name)) for d in PARAMETERS
            },
        }
        policy = sensor_failure_policy.effective_policy(session, zone)
        outdoor = outdoor_reading(session, setting, now)
        values = policy.profile.values
        inputs[str(zone.id)] = {
            "setpoint_c": str(policy.emergency_setpoint_c),
            "profile": {
                "fixed_on_seconds": values.fixed_on_seconds,
                "fixed_off_seconds": values.fixed_off_seconds,
                "warm_restart_hysteresis_k": str(values.warm_restart_hysteresis_k),
                "curve_points": [
                    {
                        "outdoor_c": str(p.outdoor_c),
                        "on_seconds": p.on_seconds,
                        "off_seconds": p.off_seconds,
                    }
                    for p in values.curve_points
                ],
            },
            "profile_version": policy.profile.version,
            "outdoor": {"value_c": s(outdoor.temperature_c), "usable": outdoor.status == OK},
            "min_on_seconds": parameters.min_on_seconds,
            "min_off_seconds": parameters.min_off_seconds,
        }
        actuators[str(zone.id)] = [
            {"zone_device_id": zd.id, "mode": zd.thermostat_mode, "device_id": zd.device_id}
            for zd in session.scalars(
                select(ZoneDevice)
                .join(lookup.DeviceRole, lookup.DeviceRole.id == ZoneDevice.device_role_id)
                .where(ZoneDevice.zone_id == zone.id, lookup.DeviceRole.code == "actuator")
                .order_by(ZoneDevice.sort_order, ZoneDevice.id)
            )
        ]
        for probe in session.scalars(
            select(ControlProbe)
            .where(ControlProbe.zone_id == zone.id, ControlProbe.started_at <= now)
            .order_by(ControlProbe.started_at, ControlProbe.id)
        ):
            probes.append(
                {
                    "zone_id": zone.id,
                    "device_id": probe.device_id,
                    "started_at": t(probe.started_at),
                    "ends_at": t(probe.ends_at),
                    "person": probe.person,
                    "min_off": max(parameters.min_off_seconds, parameters.pi_min_off_seconds),
                    **probe_json(probe),
                }
            )
    switches = {}
    for command in session.scalars(
        select(DeviceCommand)
        .join(lookup.CommandOutcome, lookup.CommandOutcome.id == DeviceCommand.outcome_id)
        .where(DeviceCommand.command == "switch", lookup.CommandOutcome.code == "executed")
        .order_by(DeviceCommand.sent_at, DeviceCommand.id)
    ):
        switches[str(command.device_id)] = [t(command.sent_at), command.payload]
    channels = []
    rows = session.execute(
        select(ControllerChannel, lookup.ChannelKind)
        .join(lookup.ChannelKind, lookup.ChannelKind.id == ControllerChannel.kind_id)
        .where(ControllerChannel.direction == "write")
        .order_by(ControllerChannel.id)
    )
    for channel, kind in rows:
        value = channel_value(session, channel, kind, now)
        if isinstance(value, Decimal):
            value = {"number": str(value)}
        elif value is not None:
            value = {"text": value}
        channels.append(
            {
                "id": channel.id,
                "device_id": channel.device_id,
                "property_name": channel.property_name,
                "kind": kind.code,
                "value": value,
            }
        )
    failures = {
        str(f.zone_id): {
            "episode_id": f.episode_id,
            "emergency": f.stage in EMERGENCY_STAGES,
            "on_replacement": f.stage == STAGE_ERSATZQUELLE,
        }
        for f in session.scalars(select(ZoneSensorFailureState))
    }
    outdoor = outdoor_reading(session, setting, now).temperature_c
    return {
        "setting": {
            "control_armed": setting.control_armed,
            "shadow_interval_seconds": setting.shadow_interval_seconds,
        },
        "zones": [
            {
                "id": z.id,
                "name": z.display_name,
                "operating_mode": z.operating_mode.code,
                "notifications": z.fault_notifications_enabled,
            }
            for z in zones
        ],
        "modes": [
            {"id": m.id, "name": m.name}
            for m in session.scalars(select(SetpointMode).order_by(SetpointMode.sort_order))
        ],
        "deleted_zones": sorted(
            int(x)
            for x in session.scalars(
                select(AuditEvent.object_id).where(
                    AuditEvent.object_type == "zone", AuditEvent.action == "delete"
                )
            )
        ),
        "views": views,
        "outdoor": s(outdoor),
        "emergency_inputs": inputs,
        "actuators": actuators,
        "devices": [
            device_json(session, d) for d in session.scalars(select(Device).order_by(Device.id))
        ],
        "write_channels": channels,
        "failures": failures,
        "rows": [row_json(x) for x in session.scalars(select(ActuatorEmergencyState))],
        "last_switch_commands": switches,
        "probes": probes,
        "matter_config": json.dumps(
            integration_functions.published_config(session, integration_functions.MATTER),
            separators=(",", ":"),
        ),
    }


class Client:
    def __init__(self, log, link, plan, generation=0):
        self.log, self.link, self.plan = log, link, plan
        self.connection_generation = generation

    async def publishing(self, topic, payload, *, switches, retained=False):
        self.log.append([self.link, topic, payload, switches, retained])
        answer = self.plan.get(topic)
        if answer == "raise":
            raise RuntimeError("boom")
        return answer != "refuse"


class Transport:
    def __init__(self, log, mode):
        self.log, self.mode = log, mode

    async def send(self, device_uuid, namespace, method, payload):
        self.log.append([device_uuid, json.dumps(payload)])
        if self.mode == "device_error":
            raise MerossError("Geraet schweigt")
        if self.mode == "connect_error":
            raise RuntimeError("refused")
        header = {"method": "ERROR" if self.mode == "error_method" else "SETACK"}
        if self.mode == "no_method":
            header = {}
        body = {}
        if self.mode == "echo":
            body = payload
        if self.mode == "mismatch":
            body = {"togglex": {"channel": 0, "onoff": 1 - payload["togglex"]["onoff"]}}
        if self.mode == "partial":
            body = {"togglex": {"channel": "0"}}
        return {"header": header, "payload": body}


def topics_of(data):
    return [f"zigbee2mqtt/{d['external_id']}/set" for d in data["devices"]] + [
        "thermoctl/availability",
        "thermoctl/state/armed",
    ]


async def scenario(r, number):
    engine = create_engine(
        "sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False}
    )
    Base.metadata.create_all(engine)
    steps = []
    invalidations = []
    publishing.invalidate_meross_session = lambda cache: invalidations.append(True)
    with Session(engine) as session:
        plant = Plant(r, session)
        state = publishing.PublicationState()
        cache = MerossSessionCache()
        external = r.random() < 0.25
        generation = 0
        startup = r.random() < 0.8
        now = START
        for _ in range(r.randint(1, 8)):
            now += timedelta(seconds=r.choice([0, 1, 21, 61, 250, 700, 0.5]))
            plant.mutate(now)
            before = world(session, now)
            if r.random() < 0.2:
                generation += 1
            plan = {
                topic: r.choice(["refuse", "raise"])
                for topic in topics_of(before)
                if r.random() < 0.12 and not topic.startswith("thermoctl/")
            }
            # A raising client on a display channel ends the whole cycle in Python; refuse there.
            displays = {
                d["external_id"]
                for d in before["devices"]
                if any(c["device_id"] == d["id"] for c in before["write_channels"])
            }
            for topic in list(plan):
                if any(topic.endswith(f"/{name}/set") for name in displays):
                    plan[topic] = "refuse"
            if r.random() < 0.1:
                plan["thermoctl/availability"] = "refuse"
            meross_mode = r.choice(
                [
                    "ok",
                    "echo",
                    "ok",
                    "mismatch",
                    "partial",
                    "error_method",
                    "no_method",
                    "device_error",
                    "connect_error",
                    "absent",
                ]
            )
            cache.last_rejection = r.choice([None, "zu viele Anmeldungen"])
            sent_log, meross_log = [], []
            zigbee = Client(sent_log, "devices", plan, generation) if external else None
            commands_before = (
                session.scalar(select(DeviceCommand.id).order_by(DeviceCommand.id.desc()).limit(1))
                or 0
            )
            decisions_before = (
                session.scalar(
                    select(ActuatorDecision.id).order_by(ActuatorDecision.id.desc()).limit(1)
                )
                or 0
            )
            invalidations.clear()
            notices = []
            primary = not external or r.random() < 0.85
            count = await publishing.cycle(
                session,
                Client(sent_log, "primary", plan) if primary else None,
                state,
                "thermoctl",
                now,
                meross_transport=None
                if meross_mode == "absent"
                else Transport(meross_log, meross_mode),
                meross_session_cache=cache,
                meross_switching_allowed=startup,
                notices=notices,
                zigbee_client=zigbee,
            )
            session.commit()
            # A device reports right after the cycle, and both kinds of notice go out.
            devices_link = zigbee if zigbee is not None else Client(sent_log, "primary", plan)
            reporting = r.choice(before["devices"])["id"]
            displayed = 0
            if (
                plan.get(f"zigbee2mqtt/{before['devices'][0]['external_id']}/set") != "raise"
                and "raise" not in plan.values()
            ):
                displayed = await publishing.send_display_values_on_report(
                    session,
                    devices_link,
                    state,
                    get_settings().z2m_external_base_topic
                    if external
                    else get_settings().mqtt_base_topic,
                    reporting,
                    now,
                )
            window = r.random() < 0.5
            notice = FaultNotice(
                key=("fenster:" if window else "sensor:") + str(r.choice(before["zones"])["id"]),
                severity=r.choice(["stoerung", "entwarnung"]),
                title='Fühler "ö"',
                text="Zeile\n</>",
                kind="sensor_fault",
            )
            send = publishing.send_window_alarm_notice if window else publishing.send_fault_notice
            await send(Client(sent_log, "primary", plan), notice, "thermoctl")
            session.commit()
            outcomes = {o.id: o.code for o in session.scalars(select(lookup.CommandOutcome))}
            sources = {o.id: o.code for o in session.scalars(select(lookup.ActorSource))}
            after = {
                "sent": count,
                "displayed": displayed,
                "publications": sent_log,
                "meross": meross_log,
                "invalidated": len(invalidations),
                "commands": [
                    [
                        t(c.sent_at),
                        sources[c.source_id],
                        c.zone_id,
                        c.zone_name,
                        c.device_id,
                        c.device_name,
                        c.command,
                        c.payload,
                        outcomes[c.outcome_id],
                        c.error,
                        c.reason,
                    ]
                    for c in session.scalars(
                        select(DeviceCommand)
                        .where(DeviceCommand.id > commands_before)
                        .order_by(DeviceCommand.id)
                    )
                ],
                "decisions": [
                    [
                        d.episode_id,
                        d.zone_device_id,
                        d.zone_name,
                        d.device_name,
                        t(d.decided_at),
                        d.action,
                        d.reason_code,
                        d.reason,
                        d.phase,
                        t(d.phase_deadline_at),
                        d.cycle_source,
                        d.on_seconds,
                        d.off_seconds,
                        s(d.outdoor_c),
                        d.profile_version,
                    ]
                    for d in session.scalars(
                        select(ActuatorDecision)
                        .where(ActuatorDecision.id > decisions_before)
                        .order_by(ActuatorDecision.id)
                    )
                ],
                "rows": sorted(
                    (row_json(x) for x in session.scalars(select(ActuatorEmergencyState))),
                    key=lambda x: x["zone_device_id"],
                ),
                "probes": sorted(
                    (
                        probe_json(p)
                        for p in session.scalars(
                            select(ControlProbe).where(ControlProbe.started_at <= now)
                        )
                    ),
                    key=lambda x: x["id"],
                ),
                "notices": [[n.key, n.severity, n.title, n.text] for n in notices],
            }
            steps.append(
                {
                    "now": t(now),
                    "world": before,
                    "leader": leader(session),
                    "plan": plan,
                    "meross_mode": meross_mode,
                    "meross_rejection": cache.last_rejection,
                    "primary": primary,
                    "generation": generation if external else None,
                    "expected": after,
                    "reporting": reporting,
                    "notice": [notice.key, notice.severity, notice.title, notice.text],
                }
            )
        base = get_settings()
        config = {
            "prefix": "thermoctl",
            "zigbee_base": base.z2m_external_base_topic if external else base.mqtt_base_topic,
            "external_device_prefix": base.external_zigbee_device_prefix() if external else None,
            "armed_at_startup": startup,
        }
    engine.dispose()
    return {"number": number, "config": config, "steps": steps}


def leader(session):
    claim = session.get(ClusterClaim, 1)
    return claim is None or claim.holder_id == "me"


def kinds(scenario):
    found = set()
    for step in scenario["steps"]:
        expected = step["expected"]
        found |= {(c[6], c[8]) for c in expected["commands"]}
        found |= {("meross", step["meross_mode"]) for _ in expected["meross"][:1]}
        found |= {("notice", n[1]) for n in expected["notices"]}
        if expected["displayed"]:
            found.add(("display report", True))
        if step["generation"] is not None:
            found.add(("external", bool(step["generation"])))
        if any(f["on_replacement"] for f in step["world"]["failures"].values()):
            found |= {("on replacement", c[6]) for c in expected["commands"]}
    return found


def cover(scenarios):
    """A few small scenarios that together show every kind of command and outcome."""
    size = {x["number"]: len(json.dumps(x)) for x in scenarios}
    missing = set().union(*(kinds(x) for x in scenarios))
    chosen = []
    while missing:
        best = max(scenarios, key=lambda x: len(kinds(x) & missing) / size[x["number"]])
        chosen.append(best)
        missing -= kinds(best)
    return sorted(chosen, key=lambda x: x["number"])


def main():
    import logging

    logging.disable(logging.CRITICAL)
    parser = argparse.ArgumentParser()
    parser.add_argument("out")
    parser.add_argument("--scenarios", type=int, default=500)
    parser.add_argument("--seed", type=int, default=1)
    parser.add_argument("--cover", action="store_true", help="keep only a small covering sample")
    args = parser.parse_args()

    async def run():
        r = random.Random(args.seed)
        return [await scenario(r, n) for n in range(args.scenarios)]

    scenarios = asyncio.run(run())
    if args.cover:
        scenarios = cover(scenarios)
    with open(args.out, "w", encoding="utf-8") as out:
        out.write(
            "[\n" + ",\n".join(json.dumps(x, separators=(",", ":")) for x in scenarios) + "\n]\n"
        )
    print(len(scenarios), "scenarios", sum(len(x["steps"]) for x in scenarios), "cycles")


if __name__ == "__main__":
    main()
