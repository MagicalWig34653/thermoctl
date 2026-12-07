from dataclasses import dataclass
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from thermoctl import audit
from thermoctl.db.models.device import DeviceCapabilityLink, ZoneDevice
from thermoctl.db.models.lookup import DeviceCapability, DeviceRole
from thermoctl.db.models.operations import Setting
from thermoctl.db.models.zone import Zone
from thermoctl.domain.pi_control import ActuatorProfile, PiEligibility, pi_eligible
from thermoctl.domain.sensor_failure_policy import (
    EffectivePolicy,
    PolicyError,
    effective_policy,
    save_zone_policy,
    validate_zone_timing,
)
from thermoctl.domain.thermostat_mode import switches

MAXIMUM_VALVE_PROTECTION_INTERVAL_DAYS = 3650
MAXIMUM_VALVE_PROTECTION_DURATION_MINUTES = 5_256_000


@dataclass(frozen=True)
class ControlParameters:
    hysteresis_k: Decimal
    min_on_seconds: int
    min_off_seconds: int
    sensor_timeout_seconds: int
    temperature_offset_k: Decimal
    window_resume_delay_seconds: int
    # The zone's cap on the solar setback in Kelvin -- inherited from
    # `setting.default_solar_setback_max_k` exactly like the six fields above.
    solar_setback_max_k: Decimal
    valve_protection_enabled: bool = False
    valve_protection_interval_days: int = 30
    valve_protection_duration_minutes: int = 10
    pi_enabled: bool = False
    pi_gain_per_k: Decimal = Decimal("0.25")
    pi_integral_time_minutes: int = 180
    pi_min_on_seconds: int = 60
    pi_min_off_seconds: int = 60
    # PI-Erweiterungen (Beta); die Vorgaben lassen das bisherige Verhalten unverändert.
    pi_surplus_decay_factor: Decimal = Decimal("1.00")
    pi_integral_separation_k: Decimal = Decimal("0.0")
    pi_feedforward_enabled: bool = False
    pi_feedforward_gain: Decimal = Decimal("0.020")
    pi_feedforward_smoothing_hours: int = 3
    pi_pulse_guard_enabled: bool = False


def on_off_actuators_only(session: Session, zone: Zone) -> bool:
    """True exactly when `Situation.on_off_actuators_only` should be — the zone has at
    least one actuator and all of them are switched by thermoctl
    (`switches(ZoneDevice.thermostat_mode)`).

    Deliberately its own tiny query rather than reusing `pi_eligibility()`:
    that one also resolves each device's capabilities for PI's own, unrelated
    eligibility question, and calling it here would run that extra work on every
    cycle for every zone, PI enabled or not, just to read the one flag this needs.
    """
    actuator_role = session.scalar(select(DeviceRole).where(DeviceRole.code == "actuator"))
    if actuator_role is None:
        return False
    flags = list(
        session.scalars(
            select(ZoneDevice.thermostat_mode).where(
                ZoneDevice.zone_id == zone.id,
                ZoneDevice.device_role_id == actuator_role.id,
            )
        )
    )
    return bool(flags) and all(switches(mode) for mode in flags)


def _or_standard[T](zone_value: T | None, default: T) -> T:
    """Only None counts as 'not set' — 0 and 0.0 are valid zone values."""
    return default if zone_value is None else zone_value


def control_parameters(session: Session, zone: Zone) -> ControlParameters:
    """The effective control parameters of a zone.

    Empty zone fields mean 'global default'. That way every value lives in exactly one
    place, and a change to the default affects every zone that has not explicitly
    overridden it.
    """
    e = session.get(Setting, 1)
    assert e is not None, "setting-Zeile fehlt — Einrichtung unvollstaendig"
    return ControlParameters(
        hysteresis_k=_or_standard(zone.hysteresis_k, e.default_hysteresis_k),
        min_on_seconds=_or_standard(zone.min_on_seconds, e.default_min_on_seconds),
        min_off_seconds=_or_standard(zone.min_off_seconds, e.default_min_off_seconds),
        sensor_timeout_seconds=_or_standard(
            zone.sensor_timeout_seconds, e.default_sensor_timeout_seconds
        ),
        temperature_offset_k=_or_standard(zone.temperature_offset_k, Decimal("0.00")),
        window_resume_delay_seconds=_or_standard(
            zone.window_resume_delay_seconds, e.default_window_resume_delay_seconds
        ),
        solar_setback_max_k=_or_standard(
            zone.solar_setback_max_k, e.default_solar_setback_max_k
        ),
        valve_protection_enabled=zone.valve_protection_enabled,
        valve_protection_interval_days=zone.valve_protection_interval_days,
        valve_protection_duration_minutes=zone.valve_protection_duration_minutes,
        pi_enabled=zone.pi_enabled,
        pi_gain_per_k=zone.pi_gain_per_k,
        pi_integral_time_minutes=zone.pi_integral_time_minutes,
        pi_min_on_seconds=zone.pi_min_on_seconds,
        pi_min_off_seconds=zone.pi_min_off_seconds,
        pi_surplus_decay_factor=zone.pi_surplus_decay_factor,
        pi_integral_separation_k=zone.pi_integral_separation_k,
        pi_feedforward_enabled=zone.pi_feedforward_enabled,
        pi_feedforward_gain=zone.pi_feedforward_gain,
        pi_feedforward_smoothing_hours=zone.pi_feedforward_smoothing_hours,
        pi_pulse_guard_enabled=zone.pi_pulse_guard_enabled,
    )


def zone_actuator_profiles(session: Session, zone: Zone) -> list[ActuatorProfile]:
    """Every device carrying the zone's `actuator` role -- self-regulating or not.

    `domain.switch_commands.switch_commands()`/`thermostat_commands()` already
    filter self-regulating devices out of their own results; `pi_eligible()` needs to
    see them anyway, because its verdict is device-accurate rather than zone-wide
    (the "Feststehender Zuschnitt" section of the PI specification, as amended): a
    self-regulating valve never receives PI's `heating` decision at all, so
    `pi_eligible()` has to know a profile is self-regulating in order to *skip* it,
    not reject the zone for it -- while a non-self-regulating thermostat-capable
    actuator still must reject the zone, since `thermostat_commands()` would turn
    PI's decision into a setpoint jump. Used by the PI eligibility check and by the
    wired control loop (`services/shadow_run.py`) alike -- one query, one meaning.
    """
    actuator_role = session.scalar(select(DeviceRole).where(DeviceRole.code == "actuator"))
    if actuator_role is None:
        return []
    switch = session.scalar(select(DeviceCapability).where(DeviceCapability.code == "switch"))
    thermostat = session.scalar(
        select(DeviceCapability).where(DeviceCapability.code == "thermostat")
    )
    rows = session.execute(
        select(ZoneDevice.device_id, ZoneDevice.thermostat_mode).where(
            ZoneDevice.zone_id == zone.id,
            ZoneDevice.device_role_id == actuator_role.id,
        )
    )
    profiles: list[ActuatorProfile] = []
    for device_id, thermostat_mode in rows:
        capability_ids = set(
            session.scalars(
                select(DeviceCapabilityLink.capability_id).where(
                    DeviceCapabilityLink.device_id == device_id
                )
            )
        )
        profiles.append(
            ActuatorProfile(
                thermostat_mode=thermostat_mode,
                has_switch_capability=switch is not None and switch.id in capability_ids,
                has_thermostat_capability=(
                    thermostat is not None and thermostat.id in capability_ids
                ),
            )
        )
    return profiles


def pi_eligibility(
    session: Session, zone: Zone, *, pi_min_on_seconds: int, pi_min_off_seconds: int
) -> PiEligibility:
    """Whether ``zone`` may switch PI (Beta) on right now.

    Shown before the switch is offered (specification section 6) and re-checked
    whenever PI is actually turned on (section 3): a zone that was eligible when it
    was enabled can become ineligible later by a device reassignment, and the
    wired control loop then falls back to hysteresis on its own -- but nothing here
    may let someone switch PI on for a zone that does not qualify in the first place.
    """
    row = session.get(Setting, 1)
    assert row is not None, "setting-Zeile fehlt — Einrichtung unvollstaendig"
    return pi_eligible(
        zone_actuator_profiles(session, zone),
        control_cycle_seconds=row.shadow_interval_seconds,
        pi_min_on_seconds=pi_min_on_seconds,
        pi_min_off_seconds=pi_min_off_seconds,
    )


def validate_pi_parameters(
    session: Session, zone: Zone, values: dict[str, Decimal | int | bool | None]
) -> None:
    """Rejects PI (Beta) configuration a zone may not use (spec sections 3 and 7).

    Runs from `save_control_parameters`, so web, REST and MCP share one bound and one
    eligibility check -- the same reason `validate_valve_protection` lives here and
    not in an adapter.
    """
    for description in PARAMETERS:
        if description.group != GROUP_PI:
            continue
        check_parameter_value(
            description,
            Decimal(values[description.name]),  # type: ignore[arg-type]
        )
    if values["pi_enabled"]:
        eligibility = pi_eligibility(
            session,
            zone,
            pi_min_on_seconds=int(values["pi_min_on_seconds"]),  # type: ignore[arg-type]
            pi_min_off_seconds=int(values["pi_min_off_seconds"]),  # type: ignore[arg-type]
        )
        if not eligibility.eligible:
            raise ParameterOutOfRange(
                "PI-Regelung (Beta) kann für diese Zone nicht eingeschaltet werden: "
                f"{eligibility.reason}"
            )


def set_window_temp_drop_detection(
    session: Session,
    zone: Zone,
    enabled: bool,
    *,
    user_id: int | None,
    token_id: int | None = None,
    source: str = "web",
) -> None:
    """The temperature-based window detection's per-zone switch (default off).

    Deliberately its own tiny function, not folded into `save_control_parameters`
    above: `Zone.window_temp_drop_detection_enabled` is not one of
    `ControlParameters`' fields and must never become one -- that dataclass is
    echoed verbatim onto REST (`api/routes.py::ControlParametersResponse`), and
    the project owner's explicit instruction is that nothing new about the window
    reaches REST, MCP, or Homebridge (see the column's own docstring in
    `db/models/zone.py`).
    """
    if zone.window_temp_drop_detection_enabled == enabled:
        return
    zone.window_temp_drop_detection_enabled = enabled
    audit.record(
        session,
        source=source,
        action="update",
        object_type="zone_settings",
        object_id=str(zone.id),
        summary=(
            f"Fenster-Erkennung aus Temperatursturz für Zone '{zone.display_name}' "
            + ("eingeschaltet" if enabled else "ausgeschaltet")
        ),
        user_id=user_id,
        token_id=token_id,
    )


def set_fault_notifications(
    session: Session,
    zone: Zone,
    enabled: bool,
    *,
    user_id: int | None,
    token_id: int | None = None,
    source: str = "web",
) -> None:
    """The per-zone switch for failure notifications (default on).

    Only the *delivery* of this zone's fault notices (webhook) depends on it --
    see `Zone.fault_notifications_enabled` and `services/notice_routing.py`. Like
    `set_window_temp_drop_detection` its own small function with its own audit
    entry, so web, REST and MCP change it the same way under the same right
    (`zone.manage`, checked by the adapter) and a change that sets the value it
    already has writes nothing.
    """
    if zone.fault_notifications_enabled == enabled:
        return
    zone.fault_notifications_enabled = enabled
    audit.record(
        session,
        source=source,
        action="update",
        object_type="zone_settings",
        object_id=str(zone.id),
        summary=(
            f"Ausfallbenachrichtigungen für Zone '{zone.display_name}' "
            + ("auf „an“ gestellt" if enabled else "auf „aus“ gestellt")
        ),
        user_id=user_id,
        token_id=token_id,
    )


def save_control_parameters(
    session: Session,
    zone: Zone,
    values: dict[str, Decimal | int | bool | None],
    *,
    user_id: int | None,
    token_id: int | None = None,
    source: str = "web",
) -> None:
    """Saves zone deviations; ``None`` restores inheritance."""
    complete = {
        name: values.get(name, getattr(zone, name))
        for name in ControlParameters.__dataclass_fields__
    }
    validate_valve_protection(complete)
    validate_inherited_parameters(zone, complete)
    validate_pi_parameters(session, zone, complete)
    if zone.sensor_failure_enabled:
        try:
            validate_zone_timing(session, zone, zone_values=complete)
        except PolicyError as exc:
            raise ParameterOutOfRange(exc.notice) from exc
    for name in ControlParameters.__dataclass_fields__:
        setattr(zone, name, complete[name])
    audit.record(
        session,
        source=source,
        action="update",
        object_type="zone_settings",
        object_id=str(zone.id),
        summary=f"Regelparameter für Zone '{zone.display_name}' geändert",
        user_id=user_id,
        token_id=token_id,
    )


def validate_inherited_parameters(
    zone: Zone, values: dict[str, Decimal | int | bool | None]
) -> None:
    """Range (and step) of every zone parameter that may inherit its value.

    The same bounds as the single value (`set_parameter`) and MCP -- the bulk save used
    to check only "not negative" for most of them. ``None`` means inherited and is
    always fine. A value the save leaves exactly as it is stored is not checked again:
    a zone that still carries an out-of-range value from before must stay editable in
    its other fields, and the interface sends every field with each save. The
    hysteresis is the exception and is always checked: its lower bound is what keeps
    the zone from switching at the setpoint (the legacy system's defect), and storage
    keeps four decimal places, so a finer value would be rounded silently.
    """
    for description in PARAMETERS:
        if description.group != GROUP_INHERITED:
            continue
        value = values[description.name]
        if value is None:
            continue
        if description.name != "hysteresis_k" and value == getattr(zone, description.name):
            continue
        check_parameter_value(description, Decimal(value))


def validate_valve_protection(values: dict[str, Decimal | int | bool | None]) -> None:
    """Reject physically meaningless valve-protection timing for every adapter."""
    interval = int(values["valve_protection_interval_days"] or 0)
    duration = int(values["valve_protection_duration_minutes"] or 0)
    if interval <= 0:
        raise ParameterOutOfRange("Ventilschutz-Abstand muss mindestens 1 Tag betragen.")
    if interval > MAXIMUM_VALVE_PROTECTION_INTERVAL_DAYS:
        raise ParameterOutOfRange(
            f"Ventilschutz-Abstand darf höchstens "
            f"{MAXIMUM_VALVE_PROTECTION_INTERVAL_DAYS} Tage betragen."
        )
    if duration <= 0:
        raise ParameterOutOfRange("Ventilschutz-Dauer muss mindestens 1 Minute betragen.")
    if duration > MAXIMUM_VALVE_PROTECTION_DURATION_MINUTES:
        raise ParameterOutOfRange(
            f"Ventilschutz-Dauer darf höchstens "
            f"{MAXIMUM_VALVE_PROTECTION_DURATION_MINUTES} Minuten betragen."
        )
    if duration > interval * 24 * 60:
        raise ParameterOutOfRange("Ventilschutz-Dauer darf nicht länger als der Abstand sein.")


class UnknownParameter(ValueError):
    """There is no control parameter of this name."""


class ParameterOutOfRange(ValueError):
    """The value lies outside the allowed bounds."""


@dataclass(frozen=True)
class ParameterDescription:
    """What a control parameter means and which values it may take.

    Lives here and not in the adapter, because by now three places need the same
    information: the form in the interface, the REST interface's schema, and the Home
    Assistant registration, which describes a `number` entity per parameter with
    minimum, maximum and step. A bound that comes out differently depending on the
    path is not a bound at all.
    """

    name: str
    label: str
    unit: str | None
    minimum: Decimal
    maximum: Decimal
    step: Decimal
    # Which field list of the zone form the parameter belongs to (see the `GROUP_*`
    # constants below); the web adapter derives its field lists from this.
    group: str = ""
    # Whether the step is a hard rule (a value off the grid is refused) or only the
    # increment the interface offers. Binding for the hysteresis (storage keeps four
    # decimal places) and for the PI parameters (specification section 7).
    binding_step: bool = False

    @property
    def integral(self) -> bool:
        return self.step == self.step.to_integral_value() and self.step >= 1


GROUP_INHERITED = "inherited"  # empty zone value = inherited from the plant default
GROUP_VALVE_PROTECTION = "valve_protection"  # timing fields; the on-off flag is its own field
GROUP_PI = "pi"  # PI (Beta) fields; the on-off flags are their own fields
GROUP_FLAG = "flag"  # on-off flags, handled outside the numeric field lists

# The one description of the bounds. The global defaults that have a zone counterpart
# (`domain.plant_settings.LIMITS`, prefix `default_`) are *built from this table*, so a zone value
# that the global default would not be allowed to take (a back door) cannot arise.
# `temperature_offset_k` has no global counterpart: it corrects a miscalibrated
# sensor, and more than ten kelvin off is no longer an offset but a broken device.
PARAMETERS: tuple[ParameterDescription, ...] = (
    ParameterDescription(
        "hysteresis_k", "Hysterese", "K", Decimal("0.0001"), Decimal("5.0"), Decimal("0.0001"),
        group=GROUP_INHERITED, binding_step=True,
    ),
    ParameterDescription(
        "min_on_seconds", "Mindest-Einschaltdauer", "s", Decimal(30), Decimal(7200), Decimal(10),
        group=GROUP_INHERITED,
    ),
    ParameterDescription(
        "min_off_seconds", "Mindest-Ausschaltdauer", "s", Decimal(30), Decimal(7200), Decimal(10),
        group=GROUP_INHERITED,
    ),
    ParameterDescription(
        "sensor_timeout_seconds", "Sensorausfall nach", "s",
        Decimal(60), Decimal(86400), Decimal(30),
        group=GROUP_INHERITED,
    ),
    ParameterDescription(
        "temperature_offset_k", "Sensorabgleich", "K",
        Decimal("-10.0"), Decimal("10.0"), Decimal("0.1"),
        group=GROUP_INHERITED,
    ),
    ParameterDescription(
        "window_resume_delay_seconds", "Nachlauf nach Fensterschluss", "s",
        Decimal(0), Decimal(3600), Decimal(10),
        group=GROUP_INHERITED,
    ),
    # Unlike `temperature_offset_k`, this one has a global counterpart:
    # `setting.default_solar_setback_max_k`, whose bound `domain.plant_settings.LIMITS` takes
    # from this entry.
    ParameterDescription(
        "solar_setback_max_k", "Obergrenze Sonnenabsenkung", "K",
        Decimal("0.0"), Decimal("10.0"), Decimal("0.1"),
        group=GROUP_INHERITED,
    ),
    ParameterDescription(
        "valve_protection_enabled", "Ventilschutz eingeschaltet", None,
        Decimal(0), Decimal(1), Decimal(1),
        group=GROUP_FLAG,
    ),
    ParameterDescription(
        "valve_protection_interval_days", "Ventilschutz-Abstand", "Tage",
        Decimal(1), Decimal(MAXIMUM_VALVE_PROTECTION_INTERVAL_DAYS), Decimal(1),
        group=GROUP_VALVE_PROTECTION,
    ),
    ParameterDescription(
        "valve_protection_duration_minutes", "Ventilschutz-Dauer", "Minuten",
        Decimal(1), Decimal(MAXIMUM_VALVE_PROTECTION_DURATION_MINUTES), Decimal(1),
        group=GROUP_VALVE_PROTECTION,
    ),
    # Bounds and steps match the spec table exactly (section 7). The zone's own
    # `CheckConstraint`s in `db/models/zone.py` repeat them (a database cannot read this
    # table); `tests/test_parameter_limits_constraints.py` holds the two against each other.
    ParameterDescription(
        "pi_enabled", "PI-Regelung (Beta) eingeschaltet", None,
        Decimal(0), Decimal(1), Decimal(1),
        group=GROUP_FLAG,
    ),
    ParameterDescription(
        "pi_gain_per_k", "PI-Verstärkung Kp (Beta)", "1/K",
        Decimal("0.05"), Decimal("3.00"), Decimal("0.05"),
        group=GROUP_PI, binding_step=True,
    ),
    ParameterDescription(
        "pi_integral_time_minutes", "PI-Nachstellzeit Ti (Beta)", "min",
        Decimal(60), Decimal(720), Decimal(30),
        group=GROUP_PI, binding_step=True,
    ),
    ParameterDescription(
        "pi_min_on_seconds", "PI-Mindest-Einschaltdauer (Beta)", "s",
        Decimal(60), Decimal(300), Decimal(30),
        group=GROUP_PI, binding_step=True,
    ),
    ParameterDescription(
        "pi_min_off_seconds", "PI-Mindest-Ausschaltdauer (Beta)", "s",
        Decimal(60), Decimal(300), Decimal(30),
        group=GROUP_PI, binding_step=True,
    ),
    ParameterDescription(
        "pi_surplus_decay_factor", "PI-Abbau bei Überschuss (Beta)", None,
        Decimal("0.00"), Decimal("1.00"), Decimal("0.05"),
        group=GROUP_PI, binding_step=True,
    ),
    ParameterDescription(
        "pi_integral_separation_k", "PI-Integraltrennung (Beta)", "K",
        Decimal("0.0"), Decimal("2.0"), Decimal("0.1"),
        group=GROUP_PI, binding_step=True,
    ),
    ParameterDescription(
        "pi_feedforward_enabled", "PI-Vorsteuerung Außentemperatur (Beta) eingeschaltet", None,
        Decimal(0), Decimal(1), Decimal(1),
        group=GROUP_FLAG,
    ),
    ParameterDescription(
        "pi_pulse_guard_enabled", "PI-Impulsschutz eingeschaltet", None,
        Decimal(0), Decimal(1), Decimal(1),
        group=GROUP_FLAG,
    ),
    ParameterDescription(
        "pi_feedforward_gain", "PI-Vorsteuerung Faktor (Beta)", "1/K",
        Decimal("0.005"), Decimal("0.050"), Decimal("0.001"),
        group=GROUP_PI, binding_step=True,
    ),
    ParameterDescription(
        "pi_feedforward_smoothing_hours", "PI-Vorsteuerung Glättung (Beta)", "h",
        Decimal(1), Decimal(12), Decimal(1),
        group=GROUP_PI, binding_step=True,
    ),
)

# Schalter (Ein/Aus), die `set_parameter` als Wahrheitswert speichert.
BOOLEAN_PARAMETERS = tuple(
    p.name for p in PARAMETERS if p.group == GROUP_FLAG
)

BY_NAME: dict[str, ParameterDescription] = {p.name: p for p in PARAMETERS}


def check_parameter_value(description: ParameterDescription, value: Decimal) -> None:
    """The one check of a value against its description -- raises `ParameterOutOfRange`.

    Used by the zone parameters (single and bulk save, PI) and by the global defaults
    that mirror a zone parameter (`domain.plant_settings.check_number`), so a bound and its
    message exist exactly once. Order: range first, then the step where it is binding.
    """
    if not value.is_finite() or not description.minimum <= value <= description.maximum:
        raise ParameterOutOfRange(
            f"{description.label} muss zwischen {description.minimum} und "
            f"{description.maximum} liegen."
        )
    if description.binding_step:
        steps = (value - description.minimum) / description.step
        if steps != steps.to_integral_value():
            raise ParameterOutOfRange(
                f"{description.label} muss in Schritten von {description.step} liegen."
            )


def set_parameter(
    session: Session,
    zone: Zone,
    name: str,
    value: Decimal,
    *,
    user_id: int | None,
    token_id: int | None = None,
    source: str = "web",
) -> Decimal:
    """Sets **one** control parameter of the zone and leaves the rest as they are.

    `regelparameter_speichern` always takes all fields at once -- right for a form,
    wrong for a single dial in Home Assistant: it knows only its own value and would
    set every other field to whatever the caller happened to have at hand.

    The value gets fixed as a zone deviation, not as inheritance. A `number` entity
    cannot be empty, so there is no "inherits from global default" there; whoever
    wants inheritance back clears the field in the interface.
    """
    description = BY_NAME.get(name)
    if description is None:
        raise UnknownParameter(f"Den Regelparameter '{name}' gibt es nicht.")
    check_parameter_value(description, value)
    rounded = int(value) if description.integral else value
    # Take over the other fields exactly as they stand on the zone -- an inherited
    # None stays inherited. Only this one parameter gets fixed.
    values: dict[str, Decimal | int | bool | None] = {
        field: getattr(zone, field) for field in ControlParameters.__dataclass_fields__
    }
    values[name] = bool(rounded) if name in BOOLEAN_PARAMETERS else rounded
    save_control_parameters(
        session, zone, values, user_id=user_id, token_id=token_id, source=source
    )
    return Decimal(rounded)


def sensor_failure_parameters(session: Session, zone: Zone) -> EffectivePolicy:
    """Eigener Domänenvertrag: ControlParameters wird bereits von Adaptern exponiert."""
    return effective_policy(session, zone)


def save_sensor_failure_parameters(
    session: Session, zone: Zone, *, enabled: bool, profile_id: int | None,
    emergency_setpoint_c: Decimal | None, user_id: int | None,
    token_id: int | None = None, source: str = "web",
) -> None:
    """Notbetriebs-Überschreibung einer Zone -- eigene, kleine Audit-Wache wie
    `set_window_temp_drop_detection` oben: der Zonen-Regelparameterseite teilt
    sich ein Formular/einen Speichern-Knopf mit den gewöhnlichen Regelparametern
    (Auftrag 8a), die selbst bei jedem Speichern unbedingt ihren eigenen
    `zone_settings`-Eintrag schreiben. Ohne diese Wache hätte *jedes* Speichern
    der Seite, auch ohne jede Notbetriebs-Änderung, einen zweiten, inhaltsgleichen
    Eintrag hinterlassen -- unnötiges Rauschen im Protokoll, nicht nur kosmetisch
    (es hätte `tests/test_daily_views.py`s „genau ein Eintrag je Speichern,
    sofern sich etwas ändert"-Zusicherung für das Fenstersturz-Feld mit verdeckt).
    """
    if (
        zone.sensor_failure_enabled == enabled
        and zone.sensor_failure_profile_id == profile_id
        and zone.sensor_failure_emergency_setpoint_c == emergency_setpoint_c
    ):
        return
    save_zone_policy(session, zone, enabled=enabled, profile_id=profile_id,
                     emergency_setpoint_c=emergency_setpoint_c)
    audit.record(session, source=source, action="update", object_type="zone_settings",
                 object_id=str(zone.id),
                 summary=f"Notbetriebsparameter für Zone '{zone.display_name}' geändert",
                 user_id=user_id, token_id=token_id)
