"""Regelung, Betrieb und Einstellungen für die Svelte-Oberfläche (`/ui-api`).

Dünner Adapter (Grundsatz 6 und 7): Jeder Endpunkt ruft dieselben Domänen- und
Servicefunktionen wie zuvor die HTML-Oberfläche (Raumtechnik, Betrieb, Einstellungen,
Schnittstellen). Hier steht keine Fachregel.
Geprüft wird ausschließlich in der Domäne; dieser Adapter übersetzt deren Fehler in
`{detail, code[, field]}`.

Rechte wie in der früheren HTML-Oberfläche, in jedem Endpunkt neu geprüft:

- Raumtechnik: Zone sichtbar (`zone.read`, sonst dasselbe 404 wie unbekannt), dann
  `zone.manage` (403). Ausgleichswerte der Ersatzquelle zusätzlich `device.manage`.
- Betrieb lesen und Einstellungen lesen: `zone.read` anlagenweit. Freigabe setzen:
  `control.arm`. Einstellungen schreiben, Schnittstellen, Benachrichtigungen:
  `setting.manage`.
- Allein das Recht entscheidet; das Gruppenprofil sperrt keine dieser Seiten.
  **Ausnahme Matter** (`/matter…`): `setting.manage` **und** Anlagensicht. Ein
  Kopplungscode bringt die ganze Anlage in ein fremdes Smart-Home-System, nicht nur
  die eigene Wohnung; Wohnungskonten sind deshalb auch mit dem Recht abgewiesen
  (dieselbe Abwägung wie bei `domain/pi_view`).

**Die drei Sperren bleiben getrennt**, wie auf der Betriebsseite: gespeicherte Freigabe
(`control_armed`), MQTT-Sendefreigabe (`sending_allowed`, beim Prozessstart gebaut) und die
Rolle im Verbund (`cluster_standby`). `PUT /operation/armed` ruft nur `domain.plant_settings.arm`
und fasst `app.state.sending_allowed` nie an -- die Freigabe wirkt erst nach einem Neustart.

Die Schnittstellenübersicht maskiert Geheimnisse: Passwörter und Tokens der
Schnittstellen kommen aus der Domäne bereits als "hinterlegt"/"nicht hinterlegt"; die
Webhook-Adresse (kann ein Geheimnis im Pfad tragen) wird auf Schema und Rechner gekürzt.
Matter-Kopplungsdaten sind nur über die eigenen, geschützten Matter-Endpunkte abrufbar.
"""

from collections.abc import Callable
from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Annotated, Any, Literal, cast
from urllib.parse import urlsplit

from anyio import from_thread
from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, StrictBool, StrictInt
from sqlalchemy import select
from sqlalchemy.orm import Session

from thermoctl import audit
from thermoctl.auth.dependencies import csrf_protection, current_principal, get_session
from thermoctl.config import DEFAULT_MEROSS_API_BASE, Settings, get_settings
from thermoctl.db.base import utcnow
from thermoctl.db.models.device import Device
from thermoctl.db.models.lookup import SensorStatus
from thermoctl.db.models.sensor_failure import SensorFailureProfile
from thermoctl.db.models.state import ZoneState
from thermoctl.db.models.zone import Zone
from thermoctl.domain import integration_functions, matter_bridge, pi_view
from thermoctl.domain.authz import has_permission, visible_zones
from thermoctl.domain.device_assignment import CapabilityMissing
from thermoctl.domain.fault_notice import with_recipient
from thermoctl.domain.interfaces import homebridge_zone_configs, overview
from thermoctl.domain.meross_account import with_account
from thermoctl.domain.outdoor import outdoor_reading, set_outdoor_temperature_source
from thermoctl.domain.plant_settings import (
    GANZZAHLIG,
    LABELS,
    LIMITS,
    TEMPORARY_SETPOINT_GANZZAHLIG,
    TEMPORARY_SETPOINT_LABELS,
    TEMPORARY_SETPOINT_LIMITS,
    WINDOW_ALARM_GANZZAHLIG,
    WINDOW_ALARM_LABELS,
    WINDOW_ALARM_LIMITS,
    WINDOW_TEMP_DROP_GANZZAHLIG,
    WINDOW_TEMP_DROP_LABELS,
    WINDOW_TEMP_DROP_LIMITS,
    ControlError,
    arm,
    save_sensor_failure_backup_offset,
    save_sensor_failure_plant_defaults,
    save_settings,
    save_solar_location,
    save_window_alarm_settings,
    save_window_temp_drop_settings,
    settings,
)
from thermoctl.domain.principal import Principal
from thermoctl.domain.schedule import resolved_setpoint
from thermoctl.domain.sensor_failure_policy import (
    CurvePoint,
    PolicyError,
    ProfileValues,
    effective_default_profile,
    list_backup_offset_candidates,
)
from thermoctl.domain.sensor_failure_policy import read_defaults as read_sensor_failure_defaults
from thermoctl.domain.setting_row import read_setting
from thermoctl.domain.statistics import pi_switching_model
from thermoctl.domain.time import utc_iso
from thermoctl.domain.ui_profile import WebUiProfile
from thermoctl.domain.zone_settings import (
    BY_NAME,
    ControlParameters,
    ParameterOutOfRange,
    control_parameters,
    pi_eligibility,
    save_control_parameters,
    save_sensor_failure_parameters,
    sensor_failure_parameters,
    set_fault_notifications,
    set_window_temp_drop_detection,
    validate_pi_parameters,
    validate_valve_protection,
)
from thermoctl.domain.zones import latest_decisions_by_zone
from thermoctl.integrations import notification
from thermoctl.services import cluster, publishing
from thermoctl.services.emergency_state import zone_emergency_view
from thermoctl.services.meross_refresh import _start_meross_refresh
from thermoctl.web.forms import FormError
from thermoctl.web.shared.control import PI_FALLBACK_LABELS, TEST_COOLDOWN
from thermoctl.web.shared.zone_parameters import (
    ERBENDE_FELDER,
    FELDER,
    PI_FELDER,
    check_parameters,
    check_solar_gain_factor,
)
from thermoctl.web.ui_api_rooms import (
    ActuationOut,
    RoomApiError,
    _actuation,
    _RoomsRoute,
    decimal_text,
    forbidden,
    need,
    require_setting,
    validation_error,
    visible_zone_or_404,
)

router = APIRouter(
    prefix="/ui-api",
    dependencies=[Depends(csrf_protection)],
    include_in_schema=False,
    route_class=_RoomsRoute,
)

Sess = Annotated[Session, Depends(get_session, scope="function")]
Prin = Annotated[Principal, Depends(current_principal)]

#: Zahlen kommen als Text oder ganze Zahl; die Domäne prüft den Inhalt.
Number = str | int | None


# -- Rechte -----------------------------------------------------------------------------


def _need_zone_manage(session: Session, principal: Principal, zone_id: int) -> Zone:
    zone = visible_zone_or_404(session, principal, zone_id)
    if not has_permission(principal, "zone.manage", zone.id):
        raise forbidden()
    return zone


def _text(value: Number) -> str:
    return "" if value is None else str(value).strip()


def _num(value: object) -> str:
    """Decimal as plain text: at least two, at most the stored decimal places.

    Hysteresis columns keep four places (`0.7000`); trailing zeros beyond the second
    place are dropped so the interface still shows `0.70`, while `0.0001` stays intact.
    """
    if not isinstance(value, Decimal):
        return str(value)
    text = format(value, "f")
    if "." in text:
        whole, _, fraction = text.partition(".")
        if len(fraction) > 2:
            text = f"{whole}.{fraction.rstrip('0').ljust(2, '0')}"
    return text


# -- Raumtechnik: Ausgabe -----------------------------------------------------------------


class ParameterLimitOut(BaseModel):
    minimum: str
    maximum: str
    step: str
    unit: str | None
    label: str


class ParameterOut(BaseModel):
    """Eigener Wert und wirksamer Wert getrennt: `own` ist `null`, wenn die Zone erbt."""

    own: str | None
    effective: str
    inherited: bool
    source: Literal["zone", "plant", "default"]
    limit: ParameterLimitOut


class PiOut(BaseModel):
    enabled: bool
    gain_per_k: str
    integral_time_minutes: int
    min_on_seconds: int
    min_off_seconds: int
    surplus_decay_factor: str
    integral_separation_k: str
    feedforward_enabled: bool
    pulse_guard_enabled: bool
    feedforward_gain: str
    feedforward_smoothing_hours: int
    eligible: bool
    eligibility_reason: str
    limits: dict[str, ParameterLimitOut]


class ValveProtectionOut(BaseModel):
    enabled: bool
    interval_days: int
    duration_minutes: int


class ProfileOptionOut(BaseModel):
    id: int
    name: str


class ZoneSensorFailureOut(BaseModel):
    own_enabled: bool
    own_profile_id: int | None
    own_emergency_setpoint_c: str | None
    effective_profile_id: int
    effective_profile_name: str
    profile_source: str
    effective_emergency_setpoint_c: str
    setpoint_source: str
    profiles: list[ProfileOptionOut]


class BackupOffsetOut(BaseModel):
    assignment_id: int
    device_name: str
    offset_k: str


class SwitchingModelRowOut(BaseModel):
    id: str
    per_hour: int
    per_day: int
    per_year: int


class PiSwitchingModelOut(BaseModel):
    """Modellrechnung zum Verschleißhinweis an der PI-Regelung; der Server rechnet."""

    rows: list[SwitchingModelRowOut]
    worst_case_per_year: int
    assumed_lifetime_operations: int
    worst_case_ratio: str


class ParametersOut(BaseModel):
    zone_id: int
    name: str
    control: dict[str, ParameterOut]
    solar_gain_factor: str
    valve_protection: ValveProtectionOut
    pi: PiOut
    window_temp_drop_detection_enabled: bool
    fault_notifications_enabled: bool
    sensor_failure: ZoneSensorFailureOut
    #: `null`, wenn dieser Principal die Ausgleichswerte nicht sehen darf (`device.manage`).
    backup_offsets: list[BackupOffsetOut] | None
    assumed_relay_lifetime_operations: int
    pi_switching_model: PiSwitchingModelOut


# -- Raumtechnik: Eingabe -----------------------------------------------------------------


class BackupOffsetIn(BaseModel):
    assignment_id: int
    offset_k: Number = None


class ParametersIn(BaseModel):
    """Nur gesendete Felder ändern etwas; ein fehlendes Feld bleibt unverändert.

    Abweichung zum früheren HTML-Formular, das immer alles sendete: Dort bedeutet ein leeres Feld
    "erben" und ein fehlender Haken "aus". Hier ist `null` bei einem erbbaren Feld
    "erben", ein fehlendes Feld "unverändert" -- ein Teil-Aufruf kann so nie still
    etwas ausschalten.
    """

    hysteresis_k: Number = None
    min_on_seconds: Number = None
    min_off_seconds: Number = None
    sensor_timeout_seconds: Number = None
    temperature_offset_k: Number = None
    window_resume_delay_seconds: Number = None
    solar_setback_max_k: Number = None
    solar_gain_factor: Number = None
    valve_protection_enabled: bool | None = None
    valve_protection_interval_days: Number = None
    valve_protection_duration_minutes: Number = None
    pi_enabled: bool | None = None
    pi_confirm: bool = False
    pi_gain_per_k: Number = None
    pi_integral_time_minutes: Number = None
    pi_min_on_seconds: Number = None
    pi_min_off_seconds: Number = None
    pi_surplus_decay_factor: Number = None
    pi_integral_separation_k: Number = None
    pi_feedforward_enabled: bool | None = None
    pi_pulse_guard_enabled: bool | None = None
    pi_feedforward_gain: Number = None
    pi_feedforward_smoothing_hours: Number = None
    window_temp_drop_detection_enabled: bool | None = None
    fault_notifications_enabled: bool | None = None
    sensor_failure_enabled: bool | None = None
    sensor_failure_profile_id: int | None = None
    sensor_failure_emergency_setpoint_c: Number = None
    backup_offsets: list[BackupOffsetIn] | None = None


# -- Raumtechnik: Hilfen ------------------------------------------------------------------


def _limit(name: str) -> ParameterLimitOut:
    description = BY_NAME[name]
    return ParameterLimitOut(
        minimum=_num(description.minimum),
        maximum=_num(description.maximum),
        step=_num(description.step),
        unit=description.unit,
        label=description.label,
    )


def _parameters(session: Session, principal: Principal, zone: Zone) -> ParametersOut:
    effective: ControlParameters = control_parameters(session, zone)
    control: dict[str, ParameterOut] = {}
    for name in ERBENDE_FELDER:
        own = getattr(zone, name)
        source: Literal["zone", "plant", "default"]
        if own is not None:
            source = "zone"
        elif name == "temperature_offset_k":
            source = "default"  # kein Anlagenwert; die Domäne erbt hier fest 0
        else:
            source = "plant"
        control[name] = ParameterOut(
            own=_num(own) if own is not None else None,
            effective=_num(getattr(effective, name)),
            inherited=own is None,
            source=source,
            limit=_limit(name),
        )
    eligibility = pi_eligibility(
        session,
        zone,
        pi_min_on_seconds=effective.pi_min_on_seconds,
        pi_min_off_seconds=effective.pi_min_off_seconds,
    )
    policy = sensor_failure_parameters(session, zone)
    profiles = session.scalars(
        select(SensorFailureProfile).order_by(SensorFailureProfile.name, SensorFailureProfile.id)
    ).all()
    offsets: list[BackupOffsetOut] | None = None
    if has_permission(principal, "device.manage", zone.id):
        offsets = [
            BackupOffsetOut(
                assignment_id=candidate.zone_device_id,
                device_name=candidate.device_name,
                offset_k=_num(candidate.offset_k),
            )
            for candidate in list_backup_offset_candidates(session, zone)
        ]
    lifetime = settings(session).assumed_relay_lifetime_operations
    model = pi_switching_model(lifetime)
    return ParametersOut(
        zone_id=zone.id,
        name=zone.display_name,
        control=control,
        solar_gain_factor=_num(zone.solar_gain_factor),
        valve_protection=ValveProtectionOut(
            enabled=zone.valve_protection_enabled,
            interval_days=zone.valve_protection_interval_days,
            duration_minutes=zone.valve_protection_duration_minutes,
        ),
        pi=PiOut(
            enabled=zone.pi_enabled,
            gain_per_k=_num(zone.pi_gain_per_k),
            integral_time_minutes=zone.pi_integral_time_minutes,
            min_on_seconds=zone.pi_min_on_seconds,
            min_off_seconds=zone.pi_min_off_seconds,
            surplus_decay_factor=_num(zone.pi_surplus_decay_factor),
            integral_separation_k=_num(zone.pi_integral_separation_k),
            feedforward_enabled=zone.pi_feedforward_enabled,
            pulse_guard_enabled=zone.pi_pulse_guard_enabled,
            feedforward_gain=_num(zone.pi_feedforward_gain),
            feedforward_smoothing_hours=zone.pi_feedforward_smoothing_hours,
            eligible=eligibility.eligible,
            eligibility_reason=eligibility.reason,
            limits={name: _limit(name) for name in PI_FELDER},
        ),
        window_temp_drop_detection_enabled=zone.window_temp_drop_detection_enabled,
        fault_notifications_enabled=zone.fault_notifications_enabled,
        sensor_failure=ZoneSensorFailureOut(
            own_enabled=zone.sensor_failure_enabled,
            own_profile_id=zone.sensor_failure_profile_id,
            own_emergency_setpoint_c=decimal_text(zone.sensor_failure_emergency_setpoint_c),
            effective_profile_id=policy.profile.id,
            effective_profile_name=policy.profile.values.name,
            profile_source=policy.profile_source,
            effective_emergency_setpoint_c=_num(policy.emergency_setpoint_c),
            setpoint_source=policy.setpoint_source,
            profiles=[ProfileOptionOut(id=row.id, name=row.name) for row in profiles],
        ),
        backup_offsets=offsets,
        assumed_relay_lifetime_operations=lifetime,
        pi_switching_model=PiSwitchingModelOut(
            rows=[
                SwitchingModelRowOut(
                    id=row.id, per_hour=row.per_hour, per_day=row.per_day, per_year=row.per_year
                )
                for row in model.rows
            ],
            worst_case_per_year=model.worst_case_per_year,
            assumed_lifetime_operations=model.assumed_lifetime_operations,
            worst_case_ratio=format(model.worst_case_ratio, "f"),
        ),
    )


def _parameter_field_for(message: str) -> str | None:
    """Ordnet eine Domänenmeldung ohne Feldangabe dem Eingabefeld zu.

    `validate_valve_protection`, `validate_pi_parameters` und `validate_inherited_parameters`
    nennen kein Feld; die Meldung enthält aber die Bezeichnung (`BY_NAME[...].label`)
    bzw. "Ventilschutz-...".
    """
    if message.startswith("Ventilschutz-Abstand"):
        return "valve_protection_interval_days"
    if message.startswith("Ventilschutz"):
        return "valve_protection_duration_minutes"
    for name in PI_FELDER:
        if BY_NAME[name].label in message:
            return name
    if "PI-" in message:
        return "pi_enabled"
    # Bereichsmeldung eines erbbaren Feldes ("<Bezeichnung> muss zwischen ... liegen.").
    for name in ERBENDE_FELDER:
        if message.startswith(BY_NAME[name].label):
            return name
    return None


def _parameter_error(exc: ParameterOutOfRange) -> RoomApiError:
    return RoomApiError(422, str(exc), "validation", _parameter_field_for(str(exc)))


# -- Raumtechnik: Endpunkte ---------------------------------------------------------------


@router.get("/rooms/{zone_id}/parameters")
def show_parameters(zone_id: int, principal: Prin, session: Sess) -> ParametersOut:
    """Parameter einer Zone, mit Effektivwerten und Eigenwerten getrennt."""
    zone = _need_zone_manage(session, principal, zone_id)
    return _parameters(session, principal, zone)


@router.put("/rooms/{zone_id}/parameters")
def save_parameters(
    zone_id: int, body: ParametersIn, principal: Prin, session: Sess
) -> ParametersOut:
    """Parameter speichern: dieselben Prüfungen, dieselben Domänenrufe,
    dieselbe verschachtelte Transaktion; Fehler als `{detail, code: validation, field}`."""
    zone = _need_zone_manage(session, principal, zone_id)
    sent = body.model_fields_set
    may_manage_backup_offsets = has_permission(principal, "device.manage", zone.id)
    if body.backup_offsets is not None and not may_manage_backup_offsets:
        # Das Formular zeigt die Felder ohne `device.manage` gar nicht; ein JSON-Aufruf
        # würde sie sonst still ignorieren. Hier wird ausdrücklich verweigert.
        raise forbidden()

    # Ausgangslage: der gespeicherte Stand. Was gesendet wurde, ersetzt ihn.
    values: dict[str, str] = {
        name: (str(getattr(zone, name)) if getattr(zone, name) is not None else "")
        for name in FELDER
    }
    for name in (*FELDER, *PI_FELDER):
        if name in sent:
            values[name] = _text(getattr(body, name))
    for name in PI_FELDER:
        values.setdefault(name, str(getattr(zone, name)))
    raw_solar_gain_factor = _text(body.solar_gain_factor) if "solar_gain_factor" in sent else ""
    valve_enabled = (
        zone.valve_protection_enabled
        if body.valve_protection_enabled is None
        else body.valve_protection_enabled
    )
    pi_enabled = zone.pi_enabled if body.pi_enabled is None else body.pi_enabled
    pi_feedforward_enabled = (
        zone.pi_feedforward_enabled
        if body.pi_feedforward_enabled is None
        else body.pi_feedforward_enabled
    )
    pi_pulse_guard_enabled = (
        zone.pi_pulse_guard_enabled
        if body.pi_pulse_guard_enabled is None
        else body.pi_pulse_guard_enabled
    )
    window_drop = (
        zone.window_temp_drop_detection_enabled
        if body.window_temp_drop_detection_enabled is None
        else body.window_temp_drop_detection_enabled
    )
    fault_notifications = (
        zone.fault_notifications_enabled
        if body.fault_notifications_enabled is None
        else body.fault_notifications_enabled
    )
    sensor_failure_enabled = (
        zone.sensor_failure_enabled
        if body.sensor_failure_enabled is None
        else body.sensor_failure_enabled
    )
    profile_id = (
        body.sensor_failure_profile_id
        if "sensor_failure_profile_id" in sent
        else zone.sensor_failure_profile_id
    )
    emergency_text = (
        _text(body.sensor_failure_emergency_setpoint_c)
        if "sensor_failure_emergency_setpoint_c" in sent
        else (
            str(zone.sensor_failure_emergency_setpoint_c)
            if zone.sensor_failure_emergency_setpoint_c is not None
            else ""
        )
    )

    candidates = list_backup_offset_candidates(session, zone)
    backup_texts: dict[int, str] = {}
    if body.backup_offsets is not None:
        known = {candidate.zone_device_id for candidate in candidates}
        for entry in body.backup_offsets:
            if entry.assignment_id not in known:
                raise RoomApiError(
                    422,
                    "Diese Zuordnung ist für den Ausgleichswert nicht vorgesehen.",
                    "validation",
                    f"backup_offset_{entry.assignment_id}",
                )
            backup_texts[entry.assignment_id] = _text(entry.offset_k)

    try:
        checked = check_parameters({name: values[name] for name in FELDER})
        checked["valve_protection_enabled"] = valve_enabled
        for name in ("valve_protection_interval_days", "valve_protection_duration_minutes"):
            if checked[name] is None:
                checked[name] = getattr(zone, name)
        solar_gain_factor = (
            zone.solar_gain_factor
            if not raw_solar_gain_factor
            else check_solar_gain_factor(raw_solar_gain_factor)
        )
        validate_valve_protection(checked)

        pi_checked = check_parameters({name: values[name] for name in PI_FELDER})
        for name in PI_FELDER:
            if pi_checked[name] is None:
                pi_checked[name] = getattr(zone, name)
        checked.update(pi_checked)
        # Die Bestätigung wird nur in dem Moment verlangt, in dem PI für diese Zone
        # tatsächlich eingeschaltet wird -- nicht bei jedem späteren Speichern.
        if pi_enabled and not zone.pi_enabled and not body.pi_confirm:
            raise FormError(
                "pi_confirm",
                "Bitte bestätigen, dass mehr Schaltspiele und eine falsche "
                "Parametrierung verstanden wurden, bevor PI (Beta) eingeschaltet wird.",
            )
        checked["pi_enabled"] = pi_enabled
        checked["pi_feedforward_enabled"] = pi_feedforward_enabled
        checked["pi_pulse_guard_enabled"] = pi_pulse_guard_enabled
        validate_pi_parameters(session, zone, checked)

        try:
            emergency_setpoint = (
                Decimal(emergency_text.replace(",", ".")) if emergency_text else None
            )
        except InvalidOperation as exc:
            raise FormError(
                "sensor_failure_emergency_setpoint_c", "Bitte eine gültige Zahl angeben."
            ) from exc
        backup_offsets: dict[int, Decimal | None] = {}
        for assignment_id, text in backup_texts.items():
            try:
                backup_offsets[assignment_id] = Decimal(text.replace(",", ".")) if text else None
            except InvalidOperation as exc:
                raise FormError(
                    f"backup_offset_{assignment_id}", "Bitte eine gültige Zahl angeben."
                ) from exc
    except FormError as exc:
        raise validation_error(exc) from exc
    except ParameterOutOfRange as exc:
        raise _parameter_error(exc) from exc

    # Zwei getrennt validierte Domänenaufrufe (Regelparameter, Notbetriebsprofil) in einer
    # Transaktion: scheitert der zweite, nimmt der Savepoint auch den ersten zurück.
    try:
        with session.begin_nested():
            zone.solar_gain_factor = solar_gain_factor
            save_control_parameters(
                session, zone, checked, user_id=principal.user_id, token_id=principal.token_id
            )
            set_window_temp_drop_detection(
                session,
                zone,
                window_drop,
                user_id=principal.user_id,
                token_id=principal.token_id,
            )
            set_fault_notifications(
                session,
                zone,
                fault_notifications,
                user_id=principal.user_id,
                token_id=principal.token_id,
            )
            save_sensor_failure_parameters(
                session,
                zone,
                enabled=sensor_failure_enabled,
                profile_id=profile_id,
                emergency_setpoint_c=emergency_setpoint,
                user_id=principal.user_id,
                token_id=principal.token_id,
            )
            for assignment_id, offset in backup_offsets.items():
                save_sensor_failure_backup_offset(
                    session,
                    assignment_id,
                    offset,
                    user_id=principal.user_id,
                    token_id=principal.token_id,
                )
    except PolicyError as exc:
        field_map = {
            "profile_id": "sensor_failure_profile_id",
            "emergency_setpoint_c": "sensor_failure_emergency_setpoint_c",
            "fixed_on_seconds": "sensor_failure_profile_id",
            "fixed_off_seconds": "sensor_failure_profile_id",
        }
        raise RoomApiError(
            422,
            exc.notice,
            "validation",
            field_map.get(exc.field, "sensor_failure_profile_id"),
        ) from exc
    except ParameterOutOfRange as exc:
        # Aus `save_control_parameters` (Festtakt des Notbetriebsprofils gegen die
        # neuen Mindestzeiten); die frühere Oberfläche fing das nicht, 500.
        raise _parameter_error(exc) from exc
    return _parameters(session, principal, zone)


# -- Betrieb: Ausgabe ---------------------------------------------------------------------


class ClusterOut(BaseModel):
    """Die dritte Sperre: die Rolle dieser Instanz im Aktiv-Bereitschafts-Verbund."""

    instance_id: str
    standby: bool
    takeover_timeout_seconds: int


class OperationActuationOut(BaseModel):
    """Die drei Sperren getrennt -- nie zu einem "scharf" zusammengezogen.

    `armed` ist die gespeicherte Freigabe, `sending_allowed` der beim Prozessstart gebaute
    MQTT-Riegel, `cluster_standby` die Rolle im Verbund. `live` ist nur dann wahr, wenn
    Freigabe **und** Sendefreigabe stehen; `dry_run` ist das Gegenteil davon (Schattenbetrieb:
    Entscheidungen werden protokolliert, nichts geht an Aktoren). `restart_required` meint:
    gespeichert freigegeben, aber der Prozess wurde seither nicht neu gestartet.
    """

    armed: bool
    sending_allowed: bool
    cluster_standby: bool
    cluster_state: Literal["leading", "standby", "determining"]
    determining_until: str | None
    live: bool
    dry_run: bool
    restart_required: bool
    state: Literal["dry_run", "armed_restart_missing", "live"]


class DecisionDetailOut(BaseModel):
    """Die letzte Regelentscheidung samt Begründung -- eine Entscheidung, kein Schaltzustand."""

    decided_at: str
    would_heat: bool
    previous_would_heat: bool | None
    outcome_code: str
    reason: str
    temperature_c: str | None
    setpoint_c: str | None
    setpoint_reason: str
    planned_setpoint_c: str | None
    solar_setback_k: str | None
    requested_controller: str
    effective_controller: str
    controller_fallback_reason: str | None
    controller_fallback_label: str | None
    # PI-Zahlen der Entscheidung als Anteile von 0 bis 1 (nur bei PI gesetzt):
    # Integralanteil vor und nach dem Zyklus, Tastgrad roh und eingefroren, Anteil der
    # Vorsteuerung am rohen Tastgrad. Anlagentechnik: für Wohnungskonten `null`.
    pi_integral_before: str | None
    pi_integral_after: str | None
    pi_raw_duty: str | None
    pi_frozen_duty: str | None
    pi_feedforward_duty: str | None


class EmergencyActuatorOut(BaseModel):
    device_id: int
    device_name: str
    kind: str
    phase: str | None
    phase_deadline_at: str | None
    on_seconds: int | None
    off_seconds: int | None
    cycle_source: str | None
    handover_status_text: str
    restore_status_text: str


class EmergencyComparisonOut(BaseModel):
    device_id: int
    device_name: str
    sample_count: int
    mean_deviation_k: str | None
    suggested_offset_text: str | None


class EmergencyDetailOut(BaseModel):
    stage: str
    stage_label: str
    failure_started_at: str | None
    active_source_device_name: str | None
    sensor_timeout_seconds: int | None
    recovery_sample_count: int
    recovery_samples: int | None
    emergency_setpoint_c: str | None
    outdoor_status_text: str | None
    outdoor_temperature_c: str | None
    actuators: list[EmergencyActuatorOut]
    comparisons: list[EmergencyComparisonOut]


class OperationRoomOut(BaseModel):
    id: int
    name: str
    temperature_c: str | None
    setpoint_c: str
    setpoint_reason: str
    decision: DecisionDetailOut | None
    emergency: EmergencyDetailOut


class OperationOut(BaseModel):
    actuation: OperationActuationOut
    cluster: ClusterOut
    may_arm: bool
    rooms: list[OperationRoomOut]


class ArmedOut(BaseModel):
    changed: bool
    actuation: OperationActuationOut


class ArmedIn(BaseModel):
    armed: bool
    reason: str = ""


# -- Betrieb: Hilfen ----------------------------------------------------------------------


def _operation_actuation(request: Request, session: Session, row: Any) -> OperationActuationOut:
    base: ActuationOut = _actuation(request, session, row)
    live = base.state == "live"
    return OperationActuationOut(
        armed=base.control_armed,
        sending_allowed=base.sending_allowed,
        cluster_standby=base.cluster_standby,
        cluster_state=base.cluster_state,
        determining_until=base.determining_until,
        live=live,
        dry_run=not live,
        restart_required=base.state == "armed_restart_missing",
        state=base.state,
    )


def _cluster(session: Session, row: Any) -> ClusterOut:
    return ClusterOut(
        instance_id=cluster.instance_id(),
        standby=not cluster.is_leader(session, holder=cluster.instance_id()),
        takeover_timeout_seconds=cluster.takeover_timeout_seconds(row),
    )


def _operation_rooms(
    session: Session, zones: list[Zone], now: datetime, row: Any, principal: Principal
) -> list[OperationRoomOut]:
    states = {
        zone_id: state
        for zone_id, state in session.execute(
            select(ZoneState.zone_id, ZoneState)
            .join(SensorStatus, SensorStatus.id == ZoneState.sensor_status_id)
            .where(ZoneState.zone_id.in_([zone.id for zone in zones]))
        )
    }
    decisions = latest_decisions_by_zone(session, [zone.id for zone in zones])

    pi_numbers = pi_view.visible_to(principal)

    def plant(value: Decimal | None) -> str | None:
        """PI-Zahlen sind Anlagentechnik (`pi_view.visible_to`)."""
        return decimal_text(value) if pi_numbers else None

    rooms: list[OperationRoomOut] = []
    for zone in zones:
        state = states.get(zone.id)
        setpoint = resolved_setpoint(session, zone, now)
        decision = decisions.get(zone.id)
        view = zone_emergency_view(session, zone, now, row)
        rooms.append(
            OperationRoomOut(
                id=zone.id,
                name=zone.display_name,
                temperature_c=decimal_text(state.temperature_c) if state is not None else None,
                setpoint_c=format(setpoint.temperature_c, "f"),
                setpoint_reason=setpoint.reason,
                decision=(
                    DecisionDetailOut(
                        decided_at=cast("str", utc_iso(decision.decided_at)),
                        would_heat=decision.would_heat,
                        previous_would_heat=decision.previous_would_heat,
                        outcome_code=decision.outcome_code,
                        reason=pi_view.reason_for(principal, decision.reason),
                        temperature_c=decimal_text(decision.temperature_c),
                        setpoint_c=decimal_text(decision.setpoint_c),
                        setpoint_reason=decision.setpoint_reason,
                        planned_setpoint_c=decimal_text(decision.scheduled_setpoint_c),
                        solar_setback_k=decimal_text(decision.solar_setback_k),
                        requested_controller=decision.requested_controller,
                        effective_controller=decision.effective_controller,
                        controller_fallback_reason=decision.controller_fallback_reason,
                        pi_integral_before=plant(decision.pi_integral_before),
                        pi_integral_after=plant(decision.pi_integral_after),
                        pi_raw_duty=plant(decision.pi_raw_duty),
                        pi_frozen_duty=plant(decision.pi_frozen_duty),
                        pi_feedforward_duty=plant(decision.pi_feedforward_duty),
                        controller_fallback_label=(
                            PI_FALLBACK_LABELS.get(
                                decision.controller_fallback_reason,
                                decision.controller_fallback_reason,
                            )
                            if decision.controller_fallback_reason is not None
                            else None
                        ),
                    )
                    if decision is not None
                    else None
                ),
                emergency=EmergencyDetailOut(
                    stage=view.stage,
                    stage_label=view.stage_label,
                    failure_started_at=utc_iso(view.failure_started_at),
                    active_source_device_name=view.active_source_device_name,
                    sensor_timeout_seconds=view.sensor_timeout_seconds,
                    recovery_sample_count=view.recovery_sample_count,
                    recovery_samples=view.recovery_samples,
                    emergency_setpoint_c=decimal_text(view.emergency_setpoint_c),
                    outdoor_status_text=view.outdoor_status_text,
                    outdoor_temperature_c=(
                        decimal_text(view.outdoor.temperature_c)
                        if view.outdoor is not None
                        else None
                    ),
                    actuators=[
                        EmergencyActuatorOut(
                            device_id=actuator.device_id,
                            device_name=actuator.device_name,
                            kind=actuator.kind,
                            phase=actuator.phase,
                            phase_deadline_at=utc_iso(actuator.phase_deadline_at),
                            on_seconds=actuator.on_seconds,
                            off_seconds=actuator.off_seconds,
                            cycle_source=actuator.cycle_source,
                            handover_status_text=actuator.handover_status_text,
                            restore_status_text=actuator.restore_status_text,
                        )
                        for actuator in view.actuators
                    ],
                    comparisons=[
                        EmergencyComparisonOut(
                            device_id=comparison.device_id,
                            device_name=comparison.device_name,
                            sample_count=comparison.sample_count,
                            mean_deviation_k=decimal_text(comparison.mean_deviation_k),
                            suggested_offset_text=comparison.suggested_offset_text,
                        )
                        for comparison in view.comparisons
                    ],
                ),
            )
        )
    return rooms


def _control_error(exc: ControlError) -> RoomApiError:
    return RoomApiError(422, exc.notice, "validation", exc.field or None)


# -- Betrieb: Endpunkte -------------------------------------------------------------------


@router.get("/operation")
def show_operation(request: Request, principal: Prin, session: Sess) -> OperationOut:
    """Betrieb lesen: wer die Anlage sehen darf, darf das lesen."""
    need(principal, "zone.read")
    row = require_setting(session)
    zones = visible_zones(session, principal, "zone.read")
    return OperationOut(
        actuation=_operation_actuation(request, session, row),
        cluster=_cluster(session, row),
        may_arm=has_permission(principal, "control.arm"),
        rooms=_operation_rooms(session, zones, utcnow(), row, principal),
    )


@router.put("/operation/armed")
def set_armed(request: Request, body: ArmedIn, principal: Prin, session: Sess) -> ArmedOut:
    """Freigabe setzen: gleiche Domänenfunktion, gleiche Prüfung (Grund Pflicht
    beim Scharfschalten), gleicher Protokolleintrag.

    Setzt ausschließlich die **gespeicherte** Freigabe. Der MQTT-Startriegel
    (`app.state.sending_allowed`) wird hier weder gelesen noch geschrieben: Er entsteht
    beim Prozessstart, und eine Freigabe im laufenden Betrieb öffnet ihn nicht.
    """
    need(principal, "control.arm")
    row = require_setting(session)
    try:
        changed = arm(
            session,
            body.armed,
            reason=body.reason,
            user_id=principal.user_id,
            token_id=principal.token_id,
        )
    except ControlError as exc:
        raise _control_error(exc) from exc
    return ArmedOut(changed=changed, actuation=_operation_actuation(request, session, row))


# -- Einstellungen: Ausgabe ---------------------------------------------------------------


class NumberFieldOut(BaseModel):
    name: str
    label: str
    value: str
    minimum: str
    maximum: str
    integer: bool


class SolarOut(BaseModel):
    enabled: bool
    latitude: str | None
    longitude: str | None


class CurvePointModel(BaseModel):
    outdoor_c: str
    on_seconds: int
    off_seconds: int


class SensorFailureDefaultsOut(BaseModel):
    profile_id: int
    profile_name: str
    fixed_on_seconds: int
    fixed_off_seconds: int
    recovery_seconds: int
    recovery_samples: int
    warm_restart_hysteresis_k: str
    curve_points: list[CurvePointModel]
    emergency_setpoint_c: str


class DeviceOptionOut(BaseModel):
    id: int
    name: str


class OutdoorReadingOut(BaseModel):
    status: str
    temperature_c: str | None
    measured_at: str | None


class OutdoorOut(BaseModel):
    source_device_id: int | None
    source_device_name: str | None
    reading: OutdoorReadingOut
    devices: list[DeviceOptionOut]


class NotificationsOut(BaseModel):
    """Kanäle und Ergebnis des letzten Versuchs. Die Webhook-Adresse und das Token stehen
    nie hier -- nur, ob sie hinterlegt sind."""

    sensor_faults: bool
    bridge_faults: bool
    command_failures: bool
    stuck_sensor: bool
    window_alarm: bool
    tenant_reports: bool
    last_attempt_at: str | None
    last_ok: bool | None
    last_error: str | None
    webhook_configured: bool
    token_configured: bool
    # Nur Schema und Rechner (`_masked`): genug, um den Empfänger wiederzuerkennen.
    recipient_hint: str | None
    # `umgebung`: Startwert vom Server gilt; `oberflaeche`: er ist hier übergangen worden.
    recipient_source: Literal["umgebung", "oberflaeche"] | None


class SettingsOut(BaseModel):
    may_edit: bool
    defaults: list[NumberFieldOut]
    timezone: str
    solar: SolarOut
    window_alarm: list[NumberFieldOut]
    #: Einstellungen des virtuellen Fensterkontakts samt Abschaltverzögerung.
    window_temp_drop: list[NumberFieldOut]
    sensor_failure: SensorFailureDefaultsOut
    outdoor: OutdoorOut
    notifications: NotificationsOut


class NotificationTestOut(BaseModel):
    ok: bool
    status_code: int | None
    duration_seconds: float
    error: str | None


# -- Einstellungen: Eingabe ---------------------------------------------------------------


class DefaultsIn(BaseModel):
    """Alle Felder aus `domain.plant_settings.LIMITS` plus Zeitzone; was fehlt, meldet die Domäne
    ("Bitte einen Wert angeben") -- hier wird nichts aufgefüllt. Die Felder aus
    `TEMPORARY_SETPOINT_LIMITS` dürfen dazukommen, müssen es aber nicht."""

    values: dict[str, str | int]
    timezone: str


class SolarLocationIn(BaseModel):
    enabled: bool
    latitude: str | None = None
    longitude: str | None = None


class ThresholdsIn(BaseModel):
    values: dict[str, str | int]


class SensorFailureDefaultsIn(BaseModel):
    fixed_on_seconds: Number
    fixed_off_seconds: Number
    recovery_seconds: Number
    recovery_samples: Number
    warm_restart_hysteresis_k: Number
    emergency_setpoint_c: Number
    curve_points: list[CurvePointModel] = []


class OutdoorSourceIn(BaseModel):
    device_id: int | None = None


class NotificationsIn(BaseModel):
    sensor_faults: bool
    bridge_faults: bool
    command_failures: bool
    stuck_sensor: bool
    window_alarm: bool
    tenant_reports: bool


# -- Einstellungen: Hilfen ----------------------------------------------------------------


def _number_fields(
    row: Any,
    limits: dict[str, tuple[Decimal, Decimal]],
    labels: dict[str, str],
    integers: frozenset[str],
) -> list[NumberFieldOut]:
    return [
        NumberFieldOut(
            name=name,
            label=labels[name],
            value=_num(getattr(row, name)),
            minimum=_num(lower),
            maximum=_num(upper),
            integer=name in integers,
        )
        for name, (lower, upper) in limits.items()
    ]


def _settings_out(session: Session, principal: Principal) -> SettingsOut:
    row = settings(session)
    profile = effective_default_profile(session)
    outdoor_source = (
        session.get(Device, row.outdoor_temperature_source_device_id)
        if row.outdoor_temperature_source_device_id is not None
        else None
    )
    reading = outdoor_reading(session, row, utcnow())
    recipient = with_recipient(session, get_settings())
    return SettingsOut(
        may_edit=has_permission(principal, "setting.manage"),
        defaults=[
            *_number_fields(row, LIMITS, LABELS, GANZZAHLIG),
            # Travel with the defaults, so the Regelvorgaben page shows and saves them
            # without a page of its own (`domain.plant_settings.TEMPORARY_SETPOINT_LIMITS`).
            *_number_fields(
                row, TEMPORARY_SETPOINT_LIMITS, TEMPORARY_SETPOINT_LABELS,
                TEMPORARY_SETPOINT_GANZZAHLIG,
            ),
        ],
        timezone=row.timezone,
        solar=SolarOut(
            enabled=row.solar_forecast_enabled,
            latitude=decimal_text(row.solar_forecast_latitude),
            longitude=decimal_text(row.solar_forecast_longitude),
        ),
        window_alarm=_number_fields(
            row, WINDOW_ALARM_LIMITS, WINDOW_ALARM_LABELS, WINDOW_ALARM_GANZZAHLIG
        ),
        window_temp_drop=_number_fields(
            row, WINDOW_TEMP_DROP_LIMITS, WINDOW_TEMP_DROP_LABELS, WINDOW_TEMP_DROP_GANZZAHLIG
        ),
        sensor_failure=SensorFailureDefaultsOut(
            profile_id=profile.id,
            profile_name=profile.values.name,
            fixed_on_seconds=profile.values.fixed_on_seconds,
            fixed_off_seconds=profile.values.fixed_off_seconds,
            recovery_seconds=profile.values.recovery_seconds,
            recovery_samples=profile.values.recovery_samples,
            warm_restart_hysteresis_k=_num(profile.values.warm_restart_hysteresis_k),
            curve_points=[
                CurvePointModel(
                    outdoor_c=_num(point.outdoor_c),
                    on_seconds=point.on_seconds,
                    off_seconds=point.off_seconds,
                )
                for point in profile.values.curve_points
            ],
            emergency_setpoint_c=_num(read_sensor_failure_defaults(session).emergency_setpoint_c),
        ),
        outdoor=OutdoorOut(
            source_device_id=outdoor_source.id if outdoor_source is not None else None,
            source_device_name=(
                outdoor_source.display_name if outdoor_source is not None else None
            ),
            reading=OutdoorReadingOut(
                status=reading.status,
                temperature_c=decimal_text(reading.temperature_c),
                measured_at=utc_iso(reading.measured_at),
            ),
            devices=[
                DeviceOptionOut(id=device.id, name=device.display_name)
                for device in session.scalars(
                    select(Device).order_by(Device.display_name, Device.id)
                )
            ],
        ),
        notifications=NotificationsOut(
            sensor_faults=row.notify_sensor_faults,
            bridge_faults=row.notify_bridge_faults,
            command_failures=row.notify_command_failures,
            stuck_sensor=row.notify_stuck_sensor,
            window_alarm=row.notify_window_alarm,
            tenant_reports=row.notify_tenant_reports,
            last_attempt_at=utc_iso(row.notify_last_attempt_at),
            last_ok=row.notify_last_ok,
            last_error=row.notify_last_error,
            webhook_configured=recipient.notify_webhook is not None,
            token_configured=recipient.notify_webhook_token is not None,
            recipient_source=(
                # Nur erklären, wenn der Server überhaupt eine Vorgabe hat.
                ("oberflaeche" if get_settings().notify_webhook else None)
                if row.notify_webhook is not None
                else "umgebung" if recipient.notify_webhook
                else None
            ),
            recipient_hint=(
                _masked(_WEBHOOK_VARIABLE, recipient.notify_webhook)
                if recipient.notify_webhook and has_permission(principal, "setting.manage")
                else None
            ),
        ),
    )


def _known_fields(values: dict[str, str | int], allowed: dict[str, Any]) -> dict[str, str]:
    """Ein unbekannter Schlüssel ist ein Fehler, kein stilles Ignorieren."""
    for name in values:
        if name not in allowed:
            raise RoomApiError(422, "Unbekanntes Feld.", "validation", name)
    return {name: str(value).strip() for name, value in values.items()}


# -- Einstellungen: Endpunkte -------------------------------------------------------------


@router.get("/settings")
def show_settings(principal: Prin, session: Sess) -> SettingsOut:
    """Einstellungen lesen: `zone.read` anlagenweit; `may_edit` sagt, ob der
    Principal speichern darf."""
    need(principal, "zone.read")
    require_setting(session)
    return _settings_out(session, principal)


@router.put("/settings/defaults")
def save_defaults(body: DefaultsIn, principal: Prin, session: Sess) -> SettingsOut:
    """Regelvorgaben und Zeitzone (`domain.plant_settings.save_settings`)."""
    need(principal, "setting.manage")
    require_setting(session)
    values = _known_fields(body.values, {**LIMITS, **TEMPORARY_SETPOINT_LIMITS})
    try:
        save_settings(
            session,
            values,
            body.timezone,
            user_id=principal.user_id,
            token_id=principal.token_id,
        )
    except ControlError as exc:
        raise _control_error(exc) from exc
    return _settings_out(session, principal)


@router.put("/settings/solar-location")
def save_solar(body: SolarLocationIn, principal: Prin, session: Sess) -> SettingsOut:
    """Sonnenabsenkung ein/aus und Standort (`domain.plant_settings.save_solar_location`).

    Getrennt von den Regelvorgaben (wie REST): ein abgelehnter Standort lässt die
    Regelvorgaben nicht halb geschrieben zurück, weil sie gar nicht im selben Aufruf stehen.
    """
    need(principal, "setting.manage")
    require_setting(session)
    try:
        save_solar_location(
            session,
            enabled=body.enabled,
            latitude_text=body.latitude or "",
            longitude_text=body.longitude or "",
            user_id=principal.user_id,
            token_id=principal.token_id,
        )
    except ControlError as exc:
        raise _control_error(exc) from exc
    return _settings_out(session, principal)


@router.put("/settings/window-alarm")
def save_window_alarm(body: ThresholdsIn, principal: Prin, session: Sess) -> SettingsOut:
    need(principal, "setting.manage")
    require_setting(session)
    values = _known_fields(body.values, WINDOW_ALARM_LIMITS)
    try:
        save_window_alarm_settings(
            session, values, user_id=principal.user_id, token_id=principal.token_id
        )
    except ControlError as exc:
        raise _control_error(exc) from exc
    return _settings_out(session, principal)


@router.put("/settings/window-temp-drop")
def save_window_temp_drop(body: ThresholdsIn, principal: Prin, session: Sess) -> SettingsOut:
    need(principal, "setting.manage")
    require_setting(session)
    values = _known_fields(body.values, WINDOW_TEMP_DROP_LIMITS)
    try:
        save_window_temp_drop_settings(
            session, values, user_id=principal.user_id, token_id=principal.token_id
        )
    except ControlError as exc:
        raise _control_error(exc) from exc
    return _settings_out(session, principal)


@router.put("/settings/sensor-failure")
def save_sensor_failure(
    body: SensorFailureDefaultsIn, principal: Prin, session: Sess
) -> SettingsOut:
    """Notbetrieb der Anlage: Profil, Kurve, Rückkehr und Notsollwert als **eine** Einheit
    (`domain.plant_settings.save_sensor_failure_plant_defaults`,
    prüft alles vor dem ersten Schreiben)."""
    need(principal, "setting.manage")
    require_setting(session)
    current = effective_default_profile(session)
    texts = {
        name: _text(getattr(body, name))
        for name in (
            "fixed_on_seconds",
            "fixed_off_seconds",
            "recovery_seconds",
            "recovery_samples",
            "warm_restart_hysteresis_k",
            "emergency_setpoint_c",
        )
    }
    integers: dict[str, int] = {}
    for name in ("fixed_on_seconds", "fixed_off_seconds", "recovery_seconds", "recovery_samples"):
        try:
            integers[name] = int(texts[name])
        except ValueError as exc:
            raise RoomApiError(
                422, "Bitte eine ganze Zahl angeben.", "validation", name
            ) from exc
    decimals: dict[str, Decimal] = {}
    for name in ("warm_restart_hysteresis_k", "emergency_setpoint_c"):
        try:
            decimals[name] = Decimal(texts[name].replace(",", "."))
        except InvalidOperation as exc:
            raise RoomApiError(422, "Bitte eine Zahl angeben.", "validation", name) from exc
    points: list[CurvePoint] = []
    for index, point in enumerate(body.curve_points):
        try:
            points.append(
                CurvePoint(
                    Decimal(point.outdoor_c.strip().replace(",", ".")),
                    point.on_seconds,
                    point.off_seconds,
                )
            )
        except InvalidOperation as exc:
            raise RoomApiError(
                422,
                "Kennlinie: bitte überall gültige Zahlen angeben.",
                "validation",
                f"curve_points[{index}].outdoor_c",
            ) from exc
    values = ProfileValues(
        name=current.values.name,
        fixed_on_seconds=integers["fixed_on_seconds"],
        fixed_off_seconds=integers["fixed_off_seconds"],
        recovery_seconds=integers["recovery_seconds"],
        recovery_samples=integers["recovery_samples"],
        warm_restart_hysteresis_k=decimals["warm_restart_hysteresis_k"],
        curve_points=tuple(points),
    )
    try:
        save_sensor_failure_plant_defaults(
            session,
            values,
            profile_id=current.id,
            emergency_setpoint_c=decimals["emergency_setpoint_c"],
            user_id=principal.user_id,
            token_id=principal.token_id,
        )
    except (ControlError, PolicyError) as exc:
        raise RoomApiError(422, exc.notice, "validation", exc.field or None) from exc
    return _settings_out(session, principal)


@router.put("/settings/outdoor-source")
def save_outdoor_source(body: OutdoorSourceIn, principal: Prin, session: Sess) -> SettingsOut:
    """Außentemperatur-Quelle setzen oder lösen (`domain.outdoor`)."""
    need(principal, "setting.manage")
    row = require_setting(session)
    device: Device | None = None
    if body.device_id is not None:
        device = session.get(Device, body.device_id)
        if device is None:
            raise RoomApiError(
                422, "Dieses Gerät ist nicht bekannt.", "validation", "device_id"
            )
    try:
        set_outdoor_temperature_source(session, row, device, actor_id=principal.user_id)
    except CapabilityMissing as exc:
        raise RoomApiError(422, exc.notice, "validation", "device_id") from exc
    return _settings_out(session, principal)


@router.put("/settings/notifications")
def save_notifications(body: NotificationsIn, principal: Prin, session: Sess) -> SettingsOut:
    """Welche der sechs Meldungsarten hinausgehen -- schreibt wie `save_notification_preferences`
    direkt auf die Einstellungszeile (dort gibt es keine Domänenfunktion) und protokolliert
    genauso. Adresse und Token haben einen eigenen Aufruf (`save_notification_recipient`)."""
    need(principal, "setting.manage")
    row = require_setting(session)
    row.notify_sensor_faults = body.sensor_faults
    row.notify_bridge_faults = body.bridge_faults
    row.notify_command_failures = body.command_failures
    row.notify_stuck_sensor = body.stuck_sensor
    row.notify_window_alarm = body.window_alarm
    row.notify_tenant_reports = body.tenant_reports
    audit.record(
        session,
        source="web",
        action="update",
        object_type="setting",
        object_id="1",
        summary="Einstellungen für Störungsmeldungen geändert",
        user_id=principal.user_id,
        token_id=principal.token_id,
    )
    return _settings_out(session, principal)


class NotificationRecipientIn(BaseModel):
    """`None` lässt unverändert, `""` löscht. Die Werte werden nie zurückgegeben."""

    url: str | None = None
    token: str | None = None


def _check_recipient(url: str | None, token: str | None) -> None:
    """Keine Fehlermeldung zitiert die Eingabe -- beides ist geheim."""
    if url:
        try:
            parts = urlsplit(url)
            valid = (
                parts.scheme in ("http", "https")
                and bool(parts.hostname)
                and "@" not in parts.netloc
                and (parts.port is None or parts.port > 0)
            )
        except ValueError:
            valid = False
        if not valid or len(url) > 2048 or not all("!" <= c <= "~" for c in url):
            raise RoomApiError(
                422,
                "Bitte eine Adresse mit http:// oder https:// angeben, ohne Leerzeichen "
                "und ohne Benutzername.",
                "validation",
                "url",
            )
    # Der Token geht als HTTP-Kopfzeile hinaus: nur sichtbare ASCII-Zeichen.
    if token and (len(token) > 512 or not all("!" <= c <= "~" for c in token)):
        raise RoomApiError(
            422,
            "Der Token darf höchstens 512 Zeichen lang sein und weder Leerzeichen noch "
            "Umlaute enthalten.",
            "validation",
            "token",
        )


@router.put("/settings/notifications/recipient")
def save_notification_recipient(
    body: NotificationRecipientIn, principal: Prin, session: Sess
) -> SettingsOut:
    """Adresse und Token des Empfängers setzen, ändern, löschen (nur schreibbar).

    Eine neue oder gelöschte Adresse ersetzt auch den Token: Er ginge sonst an eine
    Gegenstelle, für die er nie gedacht war.
    """
    need(principal, "setting.manage")
    url, token = body.url, body.token
    if url is None and token is None:
        raise RoomApiError(422, "Es wurde nichts eingegeben.", "validation", "url")
    _check_recipient(url, token)
    row = require_setting(session)
    current = with_recipient(session, get_settings())
    if token and (url == "" or (url is None and current.notify_webhook is None)):
        raise RoomApiError(
            422, "Ein Token braucht eine Adresse.", "validation", "token"
        )
    if url is not None:
        row.notify_webhook = url
        row.notify_webhook_token = token or ""
        summary = "Adresse für Meldungen gespeichert" if url else "Adresse für Meldungen gelöscht"
    else:
        row.notify_webhook_token = token
        summary = "Token für Meldungen " + (
            "gespeichert" if token else "gelöscht"
        )
    # Das Ergebnis des letzten Versuchs gehört zum vorigen Empfänger.
    row.notify_last_attempt_at = None
    row.notify_last_ok = None
    row.notify_last_error = None
    audit.record(
        session,
        source="web",
        action="update",
        object_type="setting",
        object_id="1",
        summary=summary,
        user_id=principal.user_id,
        token_id=principal.token_id,
    )
    return _settings_out(session, principal)


class MerossAccountOut(BaseModel):
    """Das Konto, das gilt -- ohne Passwort, nur ob eines hinterlegt ist."""

    email: str | None
    api_base: str
    password_configured: bool
    source: Literal["umgebung", "oberflaeche"] | None


class MerossAccountIn(BaseModel):
    """Fehlende und leere Adresse/E-Mail lassen unverändert; löschen geht nur als Ganzes."""

    api_base: str | None = None
    email: str | None = None
    password: str | None = None


def _meross_out(session: Session) -> MerossAccountOut:
    env = get_settings()
    account = with_account(session, env)
    row = require_setting(session)
    env_account = env.meross_email is not None or env.meross_password is not None
    stored = row.meross_email is not None or row.meross_password is not None
    return MerossAccountOut(
        email=account.meross_email,
        api_base=account.meross_api_base,
        password_configured=account.meross_password is not None,
        # Wie beim Empfänger: nur erklären, wenn der Server überhaupt eine Vorgabe hat.
        source=(("oberflaeche" if stored else "umgebung") if env_account else None),
    )


def _check_meross(api_base: str | None, email: str | None, password: str | None) -> None:
    """Keine Fehlermeldung zitiert die Eingabe."""
    if api_base:
        try:
            parts = urlsplit(api_base)
            # Klartext nur zum eigenen Rechner: Die Anmeldung trägt das Passwort.
            valid = (
                (parts.scheme == "https" or parts.hostname in ("127.0.0.1", "localhost"))
                and parts.scheme in ("http", "https")
                and bool(parts.hostname)
                and "@" not in parts.netloc
                and not parts.query
                and not parts.fragment
                and (parts.port is None or parts.port > 0)
            )
        except ValueError:
            valid = False
        if not valid or len(api_base) > 2048 or not all("!" <= c <= "~" for c in api_base):
            raise RoomApiError(
                422,
                "Bitte eine Adresse mit https:// angeben, ohne Leerzeichen und ohne "
                "Benutzername.",
                "validation",
                "api_base",
            )
    if email and (len(email) > 254 or "@" not in email[1:-1] or any(c.isspace() for c in email)):
        raise RoomApiError(422, "Bitte eine gültige E-Mail-Adresse angeben.", "validation", "email")
    if password is not None and not 0 < len(password) <= 512:
        raise RoomApiError(
            422, "Das Passwort muss 1 bis 512 Zeichen lang sein.", "validation", "password"
        )


@router.get("/settings/meross")
def show_meross_account(principal: Prin, session: Sess) -> MerossAccountOut:
    need(principal, "setting.manage")
    return _meross_out(session)


def _meross_audit(session: Session, principal: Principal, summary: str) -> None:
    audit.record(
        session, source="web", action="update", object_type="setting", object_id="1",
        summary=summary, user_id=principal.user_id, token_id=principal.token_id,
    )


def _reconcile_without_loop(request: Request) -> None:
    """Die Regelschleife gleicht ein geändertes Konto selbst ab. Läuft sie nicht (beim
    Start war nichts eingerichtet), stößt das Speichern den Abgleich selbst an."""
    if not getattr(request.app.state, "shadow_loop_running", False):
        from_thread.run_sync(_start_meross_refresh, request.app, utcnow())


@router.put("/settings/meross")
def save_meross_account(
    body: MerossAccountIn, request: Request, principal: Prin, session: Sess
) -> MerossAccountOut:
    """Meross-Konto setzen oder ändern. Das Passwort ist nur schreibbar."""
    need(principal, "setting.manage")
    api_base = (body.api_base or "").strip() or None
    email = (body.email or "").strip() or None
    password = body.password
    if api_base is None and email is None and password is None:
        raise RoomApiError(422, "Es wurde nichts eingegeben.", "validation", "email")
    row = require_setting(session)
    current = with_account(session, get_settings())
    email = email or current.meross_email
    if not email:
        raise RoomApiError(422, "Bitte auch die E-Mail-Adresse angeben.", "validation", "email")
    api_base = api_base or current.meross_api_base
    if password is None and current.meross_password is not None:
        if api_base != current.meross_api_base:
            raise RoomApiError(
                422,
                "Bei einer neuen Adresse bitte das Passwort neu eingeben.",
                "validation",
                "password",
            )
        password = current.meross_password.get_secret_value()
    _check_meross(api_base, email, password)
    if password is None:
        raise RoomApiError(422, "Bitte auch das Passwort angeben.", "validation", "password")
    # Freeze all three values together, even on a partial first edit.
    row.meross_api_base = api_base
    row.meross_email = email
    row.meross_password = password
    _meross_audit(session, principal, "Meross-Konto gespeichert")
    session.commit()  # Der Abgleich liest in einer eigenen Sitzung.
    _reconcile_without_loop(request)
    return _meross_out(session)


@router.delete("/settings/meross")
def delete_meross_account(principal: Prin, session: Sess) -> MerossAccountOut:
    """Löscht das Konto; eine Vorgabe aus der Umgebung gilt danach nicht mehr."""
    need(principal, "setting.manage")
    row = require_setting(session)
    row.meross_api_base = DEFAULT_MEROSS_API_BASE
    row.meross_email = ""
    row.meross_password = ""
    _meross_audit(session, principal, "Meross-Konto gelöscht")
    return _meross_out(session)


@router.post("/settings/notifications/test")
async def send_test_notification(principal: Prin, session: Sess) -> NotificationTestOut:
    """Testmeldung: echter Versand über den Webhook-Weg, mit
    derselben Sperrzeit. Ohne Webhook oder innerhalb der Sperrzeit wird nichts gesendet
    (409/429); ein fehlgeschlagener Versand ist eine Antwort (`ok: false`), kein Fehler."""
    need(principal, "setting.manage")
    env_settings = get_settings()
    row = require_setting(session)
    env_settings = with_recipient(session, env_settings)
    if env_settings.notify_webhook is None:
        raise RoomApiError(
            409, "Ohne Adresse gibt es nichts zu testen.", "no_webhook"
        )
    last_attempt = row.notify_last_attempt_at
    now = utcnow()
    if last_attempt is not None and now - last_attempt < TEST_COOLDOWN:
        raise RoomApiError(
            429, "Bitte kurz warten -- der letzte Versuch war gerade eben.", "cooldown"
        )
    result = await notification.send_test(env_settings)
    row.notify_last_attempt_at = now
    row.notify_last_ok = result.ok
    row.notify_last_error = None if result.ok else result.error
    audit.record(
        session, source="web",
        action="notification.test_sent" if result.ok else "notification.test_failed",
        object_type="setting", object_id="1",
        summary=(
            "Testmeldung versendet" if result.ok else "Testmeldung konnte nicht versendet werden"
        ),
        user_id=principal.user_id, token_id=principal.token_id,
        # Nur die Art des Fehlers: der Fehlertext kann Teile der Webhook-URL (Pfad, Query)
        # enthalten, und das Audit ist für `audit.read` lesbar.
        detail=None if result.ok else (
            f"HTTP-Status {result.status_code}" if result.status_code else "kein Status erhalten"
        ),
    )
    return NotificationTestOut(
        ok=result.ok,
        status_code=result.status_code,
        duration_seconds=result.duration_seconds,
        error=result.error,
    )


# -- Schnittstellen -----------------------------------------------------------------------


class MatterFunctionIn(BaseModel):
    """Alle drei Felder sind Pflicht: Ein fehlendes `enabled` darf nicht als „zurücksetzen“
    gelten. `zone_id=null` meint die Anlage, `enabled=null` entfernt den eigenen Wert."""

    function: str
    zone_id: StrictInt | None
    enabled: StrictBool | None


class MatterConfirmationIn(BaseModel):
    confirm: StrictBool


class MatterWindowIn(BaseModel):
    open: StrictBool


def _need_matter(principal: Principal) -> None:
    need(principal, "setting.manage")
    # Fail-closed: nur die Anlagensicht, auch wenn später ein drittes Profil dazukommt.
    if principal.ui_profile is not WebUiProfile.ADMIN:
        raise forbidden()


def _need_matter_confirmation(body: MatterConfirmationIn) -> None:
    if not body.confirm:
        raise RoomApiError(422, "Bitte die Änderung bestätigen.", "validation", "confirm")


def _change_matter(
    principal: Principal,
    session: Session,
    command: Callable[[Settings], tuple[matter_bridge.BridgeStatus, str | None]],
    *,
    action: str,
    summary: str,
    fabric_index: int | None = None,
) -> matter_bridge.MatterStatus:
    env_settings = get_settings()
    try:
        snapshot, vendor = command(env_settings)
    except matter_bridge.BridgeTimeout:
        # Abgeschickt, aber ohne Antwort: Die Bridge kann es ausgeführt haben. Im Audit
        # festhalten, dass jemand es versucht hat, und das Ergebnis offen lassen.
        audit.record(
            session, source="web", action=f"{action}_unknown", object_type="matter",
            object_id=str(fabric_index) if fabric_index is not None else None,
            summary=f"{summary} (Ergebnis unbekannt, keine Antwort der Bridge)",
            user_id=principal.user_id, token_id=principal.token_id,
        )
        session.commit()
        raise RoomApiError(
            504, "Die Matter-Bridge hat nicht rechtzeitig geantwortet. Das Ergebnis ist "
            "unbekannt; bitte den Status neu laden.", "bridge_timeout",
        ) from None
    except matter_bridge.BridgeUnreachable:
        raise RoomApiError(
            409, "Die Matter-Bridge antwortet nicht.", "bridge_unreachable",
        ) from None
    except matter_bridge.BridgeCommandError as exc:
        if exc.code == "unknown_fabric":
            raise RoomApiError(404, "Diese Matter-Kopplung ist unbekannt.", exc.code) from None
        raise RoomApiError(502, "Die Matter-Bridge meldet einen Fehler.", exc.code) from None
    audit.record(
        session, source="web", action=action, object_type="matter",
        object_id=str(fabric_index) if fabric_index is not None else None,
        summary=summary, user_id=principal.user_id, token_id=principal.token_id,
        detail=vendor,
    )
    return matter_bridge.status(env_settings, session, snapshot=snapshot)


@router.get("/matter")
def show_matter(principal: Prin, session: Sess) -> matter_bridge.MatterStatus:
    _need_matter(principal)
    return matter_bridge.status(get_settings(), session)


_MATTER_FUNCTION_ERRORS: dict[type[ValueError], tuple[int, str, str]] = {
    integration_functions.UnknownFunction: (404, "unknown_function", "function"),
    integration_functions.UnknownZone: (404, "unknown_zone", "zone_id"),
    integration_functions.NotSwitchable: (422, "not_switchable", "function"),
    integration_functions.WrongLevel: (422, "wrong_level", "zone_id"),
    integration_functions.FunctionUnavailable: (422, "not_available", "function"),
    integration_functions.ConcurrentFunctionChange: (409, "matter_function_conflict", "function"),
}


@router.get("/matter/functions")
def show_matter_functions(principal: Prin, session: Sess) -> integration_functions.Overview:
    _need_matter(principal)
    return integration_functions.overview(session, integration_functions.MATTER)


@router.put("/matter/functions")
async def set_matter_function(
    body: MatterFunctionIn, request: Request, principal: Prin, session: Sess,
) -> integration_functions.Overview:
    """Speichert unabhängig davon, ob die Bridge läuft, und sagt es ihr sofort, wenn diese
    Instanz führt. Sonst bzw. bei einem Sendefehler holt es der nächste Zyklus nach."""
    _need_matter(principal)
    try:
        integration_functions.save_function(
            session, principal, integration_functions.MATTER,
            body.function, body.zone_id, body.enabled,
        )
    except tuple(_MATTER_FUNCTION_ERRORS) as exc:
        status_code, code, field = _MATTER_FUNCTION_ERRORS[type(exc)]
        raise RoomApiError(status_code, str(exc), code, field) from None
    publisher = getattr(request.app.state, "publisher", None)
    if publisher is not None:
        await publishing.send_matter_config(session, publisher, get_settings().mqtt_prefix)
    return integration_functions.overview(session, integration_functions.MATTER)


@router.post("/matter/window")
def set_matter_window(
    body: MatterWindowIn, principal: Prin, session: Sess,
) -> matter_bridge.MatterStatus:
    _need_matter(principal)
    return _change_matter(
        principal, session,
        lambda settings: (matter_bridge.set_window(settings, body.open), None),
        action="matter.window_opened" if body.open else "matter.window_closed",
        summary=(
            "Matter-Kopplungsfenster geöffnet"
            if body.open else "Matter-Kopplungsfenster geschlossen"
        ),
    )


@router.post("/matter/fabrics/{index}/remove")
def remove_matter_fabric(
    index: int, body: MatterConfirmationIn, principal: Prin, session: Sess,
) -> matter_bridge.MatterStatus:
    _need_matter(principal)
    _need_matter_confirmation(body)
    return _change_matter(
        principal, session, lambda settings: matter_bridge.remove_fabric(settings, index),
        action="matter.fabric_removed", summary="Matter-Kopplung entfernt", fabric_index=index,
    )


@router.post("/matter/reset-pairing")
def reset_matter_pairing(
    body: MatterConfirmationIn, principal: Prin, session: Sess,
) -> matter_bridge.MatterStatus:
    _need_matter(principal)
    _need_matter_confirmation(body)
    return _change_matter(
        principal, session, lambda settings: (matter_bridge.reset_pairing(settings), None),
        action="matter.pairing_reset", summary="Alle Matter-Kopplungen zurückgesetzt",
    )


class InterfaceDetailOut(BaseModel):
    name: str
    value: str
    source: str
    variable: str | None


class InterfaceMoreOut(BaseModel):
    label: str
    path: str


class InterfaceOut(BaseModel):
    key: str
    name: str
    purpose: str
    state: str
    finding: str
    last_attempt_at: str | None
    details: list[InterfaceDetailOut]
    hint: str | None
    more: InterfaceMoreOut | None


class HomebridgeZoneOut(BaseModel):
    zone_id: int
    zone_name: str
    config_json: str


class InterfacesOut(BaseModel):
    timezone: str
    interfaces: list[InterfaceOut]
    homebridge_zones: list[HomebridgeZoneOut]
    homebridge_broker_configured: bool


_WEBHOOK_VARIABLE = "THERMOCTL_NOTIFY_WEBHOOK"


def _masked(name: str | None, value: str) -> str:
    """Die Webhook-Adresse kann ein Geheimnis im Pfad oder in der Abfrage tragen
    (Zugangsadressen großer Dienste tun das); sie wird auf Schema und Rechner gekürzt.
    Alle anderen Werte kommen aus der Domäne bereits ohne Geheimnisse."""
    if name != _WEBHOOK_VARIABLE or value == "—":
        return value
    parts = urlsplit(value)
    if not parts.scheme or not parts.hostname:
        return "hinterlegt"
    port = f":{parts.port}" if parts.port is not None else ""
    return f"{parts.scheme}://{parts.hostname}{port}/…"


@router.get("/interfaces")
def show_interfaces(request: Request, principal: Prin, session: Sess) -> InterfacesOut:
    """Schnittstellen lesen: `setting.manage`; Zonennamen nur für sichtbare Zonen."""
    need(principal, "setting.manage")
    env_settings = get_settings()
    external = getattr(request.app.state, "external_zigbee", None)
    cache = getattr(request.app.state, "meross_session_cache", None)
    items = overview(
        session, env_settings, getattr(request.app.state, "bridge_reachable", None),
        external_connected=external is not None and external.connected,
        meross_attempt=cache.attempt_for if cache else None,
    )
    configs = homebridge_zone_configs(visible_zones(session, principal, "zone.read"), env_settings)
    row = read_setting(session)
    return InterfacesOut(
        timezone=row.timezone if row else "UTC",
        interfaces=[
            InterfaceOut(
                key=item.key,
                name=item.name,
                purpose=item.purpose,
                state=item.state,
                finding=item.finding,
                last_attempt_at=utc_iso(item.last_attempt_at),
                details=[
                    InterfaceDetailOut(
                        name=detail.name,
                        value=_masked(detail.variable, detail.value),
                        source=detail.source,
                        variable=detail.variable,
                    )
                    for detail in item.details
                ],
                hint=item.hint,
                more=(
                    InterfaceMoreOut(label=item.more[0], path=item.more[1])
                    if item.more is not None
                    else None
                ),
            )
            for item in items
        ],
        homebridge_zones=[
            HomebridgeZoneOut(
                zone_id=config.zone_id, zone_name=config.zone_name, config_json=config.config_json
            )
            for config in configs
        ],
        homebridge_broker_configured=env_settings.mqtt_host is not None,
    )
