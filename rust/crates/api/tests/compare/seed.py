# A test fixture: made-up accounts, nothing that signs in anywhere.
# ruff: noqa: S106
"""Fills a migrated database with the situation the comparison runs on.

Usage: seed.py DATABASE_URL TOKENS_JSON. Everything is made up.
"""

import json
import sys
from datetime import timedelta
from decimal import Decimal

from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from thermoctl.db.base import utcnow
from thermoctl.db.models.credential import ApiToken
from thermoctl.db.models.device import (
    Device,
    DeviceCapabilityLink,
    ZoneDevice,
    ZoneTemperatureSource,
)
from thermoctl.db.models.identity import AccessGroup, GroupPermission, User, UserAccessGroup
from thermoctl.db.models.lookup import (
    ActorSource,
    CommandOutcome,
    DeviceCapability,
    DeviceRole,
    Integration,
    OperatingMode,
    Permission,
    SensorStatus,
)
from thermoctl.db.models.measurement import DeviceHealth
from thermoctl.db.models.schedule import SchedulePoint
from thermoctl.db.models.sensor_failure import (
    ActuatorDecision,
    ActuatorEmergencyState,
    SensorFailureEpisode,
    SensorFailureSourceComparison,
    ZoneSensorFailureState,
)
from thermoctl.db.models.state import DeviceCommand, ShadowDecision, ZoneState
from thermoctl.db.models.zone import SetpointMode, Zone, ZoneSetpoint
from thermoctl.domain.credentials.tokens import issue_token
from thermoctl.setup import create_setup_token, run_setup


def _lookup(session: Session, model: type, code: str) -> int:
    return session.scalar(select(model.id).where(model.code == code))


def seed(url: str) -> dict[str, str]:
    engine = create_engine(url)
    with Session(engine) as session:
        admin = run_setup(
            session,
            username="admin",
            display_name="Verwalterin",
            password="langes-Testpasswort-1",
            timezone_name="Europe/Berlin",
            token=create_setup_token(session),
        )
        now = utcnow().replace(microsecond=0)
        modes = {m.code: m for m in session.scalars(select(SetpointMode))}
        auto = _lookup(session, OperatingMode, "auto")
        off = _lookup(session, OperatingMode, "off")
        zones = [
            Zone(name="bad", display_name="Bad", operating_mode_id=auto, sort_order=2),
            Zone(name="wohnen", display_name="Wohnzimmer „Süd“", operating_mode_id=auto,
                 sort_order=1, solar_gain_factor=Decimal("0.5")),
            Zone(name="keller", display_name="Keller", operating_mode_id=off, sort_order=3,
                 hysteresis_k=Decimal("0.2"), min_on_seconds=60,
                 temperature_offset_k=Decimal("-1.5"), sensor_failure_enabled=False),
            Zone(name="leer", display_name="Leer", operating_mode_id=auto, sort_order=4,
                 sensor_failure_enabled=False),
        ]
        session.add_all(zones)
        session.flush()
        bad, wohnen, keller, _leer = zones
        for zone, values in (
            (bad, {"komfort": "22.0", "nacht": "17.5", "frostschutz": "7.0", "eco": "19.0"}),
            (wohnen, {"komfort": "21.0", "nacht": "16.0"}),
            (keller, {"frostschutz": "0.0"}),
        ):
            for code, value in values.items():
                if code in modes:
                    session.add(ZoneSetpoint(zone_id=zone.id, setpoint_mode_id=modes[code].id,
                                             temperature_c=Decimal(value)))
        warm = next(m for c, m in modes.items() if c != "frostschutz")
        night = [m for c, m in modes.items() if c not in ("frostschutz", warm.code)][0]
        for zone in (bad, wohnen):
            for weekday in range(1, 8):
                session.add(SchedulePoint(zone_id=zone.id, weekday=weekday, minute_of_day=360,
                                          setpoint_mode_id=warm.id))
                session.add(SchedulePoint(zone_id=zone.id, weekday=weekday, minute_of_day=1320,
                                          setpoint_mode_id=night.id))

        integration = _lookup(session, Integration, "zigbee2mqtt")
        meross = _lookup(session, Integration, "meross")
        capabilities = {c.code: c.id for c in session.scalars(select(DeviceCapability))}
        roles = {r.code: r.id for r in session.scalars(select(DeviceRole))}

        def device(external: str, name: str, codes: list[str], which: int = integration,
                   **extra: object) -> Device:
            row = Device(integration_id=which, external_id=external, display_name=name,
                         last_seen_at=now - timedelta(minutes=2), **extra)
            session.add(row)
            session.flush()
            for code in codes:
                session.add(DeviceCapabilityLink(device_id=row.id,
                                                 capability_id=capabilities[code]))
            return row

        sensor = device("0x00124b0000000001", "Wandfühler Bad", ["temperature"], model="SNZB-02")
        relay = device("0x00124b0000000002", "Relais Bad", ["switch"])
        valve = device("0x00124b0000000003", "Ventil Wohnen", ["thermostat", "temperature"])
        contact = device("0x00124b0000000004", "Fenster Bad", ["contact"])
        sensor2 = device("Fühler im Flur", "Fühler Flur", ["temperature"])
        plug = device("meross-1", "Stecker", ["switch"], which=meross)
        device("0x00124b0000000007", "Ohne Fähigkeiten", [])
        for row, battery, lqi, available, age in (
            (sensor, "87.5", 120, "online", 2), (relay, None, 255, None, 1),
            (valve, "12", 30, "offline", 200), (contact, "101", None, "online", 4000),
            (plug, None, None, None, 3),
        ):
            session.add(DeviceHealth(
                device_id=row.id, battery_percent=None if battery is None else Decimal(battery),
                link_quality=lqi, availability=available, payload_count=1,
                last_payload_at=now - timedelta(minutes=age),
            ))
        relay_bad = ZoneDevice(zone_id=bad.id, device_id=relay.id, device_role_id=roles["actuator"])
        valve_wohnen = ZoneDevice(zone_id=wohnen.id, device_id=valve.id,
                                  device_role_id=roles["actuator"],
                                  temperature_backup_offset_k=Decimal("1.25"))
        session.add_all([
            relay_bad, valve_wohnen,
            ZoneDevice(
                zone_id=bad.id, device_id=contact.id, device_role_id=roles["window_contact"]
            ),
            ZoneDevice(zone_id=keller.id, device_id=plug.id, device_role_id=roles["actuator"]),
            ZoneTemperatureSource(zone_id=bad.id, device_id=sensor.id),
            ZoneTemperatureSource(zone_id=wohnen.id, device_id=sensor2.id),
        ])
        session.flush()

        ok = _lookup(session, SensorStatus, "ok")
        stale = _lookup(session, SensorStatus, "veraltet") or ok
        session.add_all([
            ZoneState(zone_id=bad.id, sensor_status_id=ok, updated_at=now,
                      temperature_c=Decimal("20.55"), measured_at=now - timedelta(minutes=1),
                      window_open=False),
            ZoneState(zone_id=wohnen.id, sensor_status_id=stale, updated_at=now,
                      temperature_c=Decimal("19.00"), measured_at=now - timedelta(hours=3),
                      sensor_stuck=True),
        ])
        source = {s.code: s.id for s in session.scalars(select(ActorSource))}
        outcomes = {o.code: o.id for o in session.scalars(select(CommandOutcome))}
        for i in range(90):
            at = now - timedelta(minutes=3 * (90 - i))
            pi = 10 <= i < 60
            session.add(ShadowDecision(
                decided_at=at, zone_id=bad.id,
                temperature_c=None if i % 17 == 0 else Decimal("19.00") + Decimal(i % 7) / 4,
                setpoint_c=Decimal("21.0"),
                scheduled_setpoint_c=None if i < 20 else Decimal("21.5"),
                solar_setback_k=None
                if i < 30
                else (Decimal("0.5") if 40 <= i < 55 else Decimal(0)),
                setpoint_reason="Zeitplan", would_heat=i % 5 < 3, outcome_code="heizen",
                reason=(f"PI-Regelung: Abweichung +1,20 K, Tastgrad 45 % ({i})" if pi
                        else f"Hysterese ({i})"),
                requested_controller="pi" if pi else "hysteresis",
                effective_controller="pi" if pi else "hysteresis",
                pi_integral_before=Decimal("0.250000") if pi else None,
                pi_integral_after=Decimal("0.300000") if pi else None,
                pi_raw_duty=Decimal("0.450000") if pi else None,
                pi_integrator_action=("zurueckgesetzt" if i in (12, 13, 30) else
                                      ("integriert" if pi else None)),
                pi_reset_reason="manuell_reset" if i in (12, 13, 30) else None,
            ))
        for i, (code, zone, name) in enumerate((
            ("executed", bad, "Relais Bad"), ("failed", bad, "Relais Bad"),
            ("suppressed", wohnen, "Ventil Wohnen"), ("failed", wohnen, "Ventil Wohnen"),
            ("executed", None, "Weg"),
        )):
            if code not in outcomes:
                continue
            session.add(DeviceCommand(
                sent_at=now - timedelta(hours=5) + timedelta(minutes=i),
                source_id=source.get("system", next(iter(source.values()))),
                zone_id=None if zone is None else zone.id,
                zone_name="Gelöscht" if zone is None else zone.display_name,
                device_id=None if zone is None else (relay.id if zone is bad else valve.id),
                device_name=name, command="set", payload='{"state":"ON"}',
                outcome_id=outcomes[code], error="Zeitüberschreitung" if code == "failed" else None,
                reason="PI-Regelung: Abweichung +1,20 K, Tastgrad 45 %",
            ))
        episode = SensorFailureEpisode(
            zone_id=wohnen.id, zone_name=wohnen.display_name,
            started_at=now - timedelta(hours=2), trigger_kind="wandfuehler", profile_version=1,
            fixed_on_seconds=600, fixed_off_seconds=1800, recovery_seconds=600,
            recovery_samples=3, warm_restart_hysteresis_k=Decimal("0.5"),
            emergency_setpoint_c=Decimal("20.00"), sensor_timeout_seconds=1800,
        )
        session.add(episode)
        session.flush()
        session.add(ZoneSensorFailureState(
            zone_id=wohnen.id, episode_id=episode.id, stage="ersatzquelle",
            failure_started_at=now - timedelta(hours=2), active_source_device_id=valve.id,
            source_measured_at=now - timedelta(minutes=5),
        ))
        session.add(ActuatorEmergencyState(
            zone_device_id=valve_wohnen.id, episode_id=episode.id, profile_version=1,
            handover_attempted_at=now - timedelta(hours=1), handover_result="executed",
        ))
        for i in range(3):
            session.add(SensorFailureSourceComparison(
                zone_id=wohnen.id, zone_name=wohnen.display_name, device_id=valve.id,
                device_name="Ventil alt", measured_at=now - timedelta(days=i), echo=False,
                usable=True, wall_probe_c=Decimal("20.00"), raw_c=Decimal("21.00") + i,
                corrected_c=Decimal("20.00"),
            ))
        session.add(ActuatorDecision(
            zone_name=bad.display_name, device_name="Relais Bad",
            zone_device_id=relay_bad.id, decided_at=now - timedelta(hours=4), action="handover",
            reason_code="uebergabe", reason="Übergabe", simulated=True, profile_version=1,
        ))

        everything = [(p.code, None) for p in session.scalars(select(Permission))]

        def token(owner: User, name: str, permissions: list, kiosk: bool = False,
                  valid_until: object = None, **extra: object) -> str:
            row, plaintext = issue_token(session, owner, name, permissions, valid_until,
                                         is_kiosk=kiosk)
            for key, value in extra.items():
                setattr(row, key, value)
            return plaintext

        def person(name: str, codes: list[str], zone: Zone | None, profile: str) -> User:
            user = User(username=name, display_name=name.title(), password_hash="x")
            group = AccessGroup(name=name, ui_profile=profile)
            session.add_all([user, group])
            session.flush()
            session.add(UserAccessGroup(user_id=user.id, access_group_id=group.id))
            ids = {p.code: p.id for p in session.scalars(select(Permission))}
            for code in codes:
                session.add(GroupPermission(access_group_id=group.id, permission_id=ids[code],
                                            zone_id=None if zone is None else zone.id))
            session.flush()
            return user

        codes = [code for code, _ in everything]
        tenant = person("mieter", codes, bad, "tenant")
        scoped = person("teil", codes, wohnen, "admin")
        nobody = person("nichts", [], None, "admin")
        reader = person("leser", ["zone.read", "device.read", "audit.read"], None, "admin")
        tokens = {
            "admin": token(admin, "admin", everything),
            "other": token(admin, "zweites", everything),
            "tenant": token(tenant, "mieter", [(c, bad.id) for c in codes]),
            "scoped": token(scoped, "teil", [(c, wohnen.id) for c in codes]),
            "none": token(admin, "ohne", []),
            "nobody": token(nobody, "nichts", []),
            "reader": token(reader, "leser", [("zone.read", None), ("device.read", None),
                                              ("audit.read", None)]),
            "kiosk": token(admin, "kiosk", everything, kiosk=True),
            "oauth": token(admin, "oauth", everything, source="oauth"),
            "expired": token(admin, "alt", everything, valid_until=now - timedelta(days=1)),
            "revoked": token(admin, "weg", everything, revoked_at=now),
        }
        assert session.scalar(select(ApiToken.id)) is not None
        session.commit()
    engine.dispose()
    return tokens


if __name__ == "__main__":
    with open(sys.argv[2], "w", encoding="utf-8") as target:
        json.dump(seed(sys.argv[1]), target)
