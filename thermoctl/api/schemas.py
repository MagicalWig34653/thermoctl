from datetime import date, datetime
from decimal import Decimal
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from thermoctl.domain.modes import MAXIMUM_TEMPERATURE_C, MINIMUM_TEMPERATURE_C
from thermoctl.domain.zone_settings import (
    BY_NAME,
    MAXIMUM_VALVE_PROTECTION_DURATION_MINUTES,
    MAXIMUM_VALVE_PROTECTION_INTERVAL_DAYS,
)


class ZoneResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    display_name: str
    solar_gain_factor: Decimal
    # Whether this zone's fault notices are delivered (webhook). The fault itself stays
    # visible either way.
    fault_notifications_enabled: bool


class WriteZone(BaseModel):
    # Strict: the former single-sensor field `temperature_source_device_id` is gone. A
    # client still sending it gets a 422 instead of a silently dropped sensor assignment.
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=64)
    display_name: str = Field(min_length=1, max_length=128)
    operating_mode_id: int
    sort_order: int = 0
    # The zone's input temperature sensors. Omitted or `null` leaves them as they are (on
    # POST: none); a list -- also an empty one -- replaces them exactly. There is any number
    # of them per zone.
    temperature_source_device_ids: list[int] | None = None
    # How much this zone gains from sunshine: 0 for not at all, 1 for a lot. The
    # default is 0, so a caller that does not know about solar setback switches it
    # off for the zone rather than silently enabling it.
    solar_gain_factor: Decimal = Field(default=Decimal(0), ge=0, le=1)
    # Switch for this zone's failure notifications. Omitted or `null` leaves it as it is
    # (on POST: on).
    fault_notifications_enabled: bool | None = None


class ModeResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    code: str
    name: str
    sort_order: int
    is_builtin: bool


class CreateMode(BaseModel):
    code: str
    name: str
    sort_order: int = 0


class SetpointEntry(BaseModel):
    mode_id: int
    temperature_c: Decimal | None


class WriteSetpoints(BaseModel):
    setpoints: list[SetpointEntry]


class SetpointResponse(BaseModel):
    mode_id: int
    mode_code: str
    mode_name: str
    temperature_c: Decimal | None
    # In words for people: what is wrong with the stored value (0 °C as frost setpoint).
    notice: str | None = None


class CreateSchedulePoint(BaseModel):
    weekday: int = Field(ge=1, le=7)
    minute_of_day: int = Field(ge=0, le=1439)
    mode_id: int


class SchedulePointResponse(BaseModel):
    id: int
    weekday: int
    minute_of_day: int
    mode_id: int
    mode_name: str


def _range(name: str) -> str:
    """The documented range of a control parameter, read from the one table.

    Documentation only: it does not check anything. The checks stay in the domain
    (`domain.zone_settings.check_parameter_value`); a `Field(ge=..., le=...)` built
    from the same numbers would be a second version that has to be kept in step.
    """
    description = BY_NAME[name]
    unit = f" {description.unit}" if description.unit else ""
    return (
        f"Zulässig {description.minimum} bis {description.maximum}{unit}, "
        f"Schritt {description.step}."
    )


class WriteControlParameters(BaseModel):
    """All control parameters of a zone at once.

    `description` of every field names the range from `domain.zone_settings.PARAMETERS`.
    It is enforced exactly like `PUT /zones/{id}/parameters/{name}` and MCP: a value outside
    it is refused with 422, an empty one means "inherited". A value the request leaves as
    it is stored is not checked again (the hysteresis always is).
    """

    hysteresis_k: Decimal | None = Field(default=None, ge=0, description=_range("hysteresis_k"))
    min_on_seconds: int | None = Field(default=None, ge=0, description=_range("min_on_seconds"))
    min_off_seconds: int | None = Field(default=None, ge=0, description=_range("min_off_seconds"))
    sensor_timeout_seconds: int | None = Field(
        default=None, ge=0, description=_range("sensor_timeout_seconds")
    )
    temperature_offset_k: Decimal | None = Field(
        default=None, description=_range("temperature_offset_k")
    )
    window_resume_delay_seconds: int | None = Field(
        default=None, ge=0, description=_range("window_resume_delay_seconds")
    )
    solar_setback_max_k: Decimal | None = Field(
        default=None, ge=0, description=_range("solar_setback_max_k")
    )
    valve_protection_enabled: bool = False
    valve_protection_interval_days: int = Field(
        default=30, gt=0, le=MAXIMUM_VALVE_PROTECTION_INTERVAL_DAYS
    )
    valve_protection_duration_minutes: int = Field(
        default=10, gt=0, le=MAXIMUM_VALVE_PROTECTION_DURATION_MINUTES
    )
    # PI (Beta), specification section 7: not inherited, not nullable. The exact
    # bounds and steps live in the domain (`domain/zone_settings.PARAMETERS`) and are
    # checked there; the descriptions read them from the same table.
    pi_enabled: bool = False
    pi_gain_per_k: Decimal = Field(
        default=Decimal("0.25"), ge=0, description=_range("pi_gain_per_k")
    )
    pi_integral_time_minutes: int = Field(
        default=180, ge=0, description=_range("pi_integral_time_minutes")
    )
    pi_min_on_seconds: int = Field(default=60, ge=0, description=_range("pi_min_on_seconds"))
    pi_min_off_seconds: int = Field(default=60, ge=0, description=_range("pi_min_off_seconds"))
    # PI-Erweiterungen (Beta): die Vorgaben lassen das bisherige Verhalten unverändert.
    pi_surplus_decay_factor: Decimal = Field(
        default=Decimal("1.00"), ge=0, description=_range("pi_surplus_decay_factor")
    )
    pi_integral_separation_k: Decimal = Field(
        default=Decimal("0.0"), ge=0, description=_range("pi_integral_separation_k")
    )
    pi_feedforward_enabled: bool = False
    # Impulsschutz (Karte 87E5B330), ab Werk aus wie die Erweiterungen oben.
    pi_pulse_guard_enabled: bool = False
    pi_feedforward_gain: Decimal = Field(
        default=Decimal("0.020"), ge=0, description=_range("pi_feedforward_gain")
    )
    pi_feedforward_smoothing_hours: int = Field(
        default=3, ge=0, description=_range("pi_feedforward_smoothing_hours")
    )


class ControlParametersResponse(WriteControlParameters):
    pass


class HealthControl(BaseModel):
    last_decision: datetime | None
    zones: int
    zones_with_heat_demand: int
    zones_without_reading: int


class HealthPerDevice(BaseModel):
    device_id: str
    battery_percent: int | None
    signal_quality: int | None


class HealthDevices(BaseModel):
    zigbee_bridge: str
    weakest_battery_percent: int | None
    worst_signal_quality: int | None
    silent_devices: int
    per_device: list[HealthPerDevice]


class HealthFault(BaseModel):
    kind: str
    since: datetime
    zone: str


class HealthResponse(BaseModel):
    """Operating state for remote monitoring -- no temperatures, setpoints,
    schedules or device names."""

    version: str
    mode: str
    control: HealthControl
    devices: HealthDevices
    open_faults: list[HealthFault]


class ControlProbeRequest(BaseModel):
    """Stellprobe aus der Ferne (Karte E5305D78). `output` is the number from
    `GET /api/v1/control-probe`; `person` and `grant_id` come from the signed fleet
    maintenance grant the agent checked, and go into the audit log only."""

    model_config = ConfigDict(extra="forbid")

    output: int = Field(ge=1)
    person: str = Field(min_length=1, max_length=255, pattern=r"^[^\x00-\x1f\x7f-\x9f]+$")
    grant_id: str = Field(pattern=r"^[0-9a-f]{32}$")


class ControlProbeResponse(BaseModel):
    """Whether the probe was admitted -- never a reading."""

    accepted: bool
    rejection: str | None
    ends_at: datetime | None


class ControlProbeStatusResponse(BaseModel):
    """Output numbers and the latest probe -- never a reading or a name.
    `last_switch`: executed | failed | suppressed | pending (not tried yet)."""

    outputs: list[int]
    active_output: int | None
    active_until: datetime | None
    last_switch: str | None


class DeviceResponse(BaseModel):
    id: int
    external_id: str
    display_name: str
    integration: str
    model: str | None
    is_group: bool
    capabilities: list[str]
    last_payload_at: datetime | None
    battery_percent: Decimal | None
    link_quality: int | None
    availability: str | None
    zones: list[str]


class ZoneStateResponse(BaseModel):
    zone_id: int
    temperature_c: Decimal | None
    measured_at: datetime | None
    sensor_status: str
    # Independent of `sensor_status` above: `True` only while the reading is
    # otherwise `ok` but has not moved for longer than configured
    # (`stuck_reading_hours`) -- the zone keeps regulating on it normally, see
    # `domain/fault_notice.py::stuck_sensor_notice`.
    sensor_stuck: bool
    window_open: bool | None
    updated_at: datetime


class DeviceCommandResponse(BaseModel):
    """One entry of the actuator command log -- read-only, see `docs/api.md`.

    `sent_at` is always timezone-aware UTC (serialized with a `Z` suffix), never a naive
    value: the internal representation is naive UTC everywhere else in this project, and
    a naive value handed to a caller in a different zone would be read as local time.
    """

    id: int
    sent_at: datetime
    source: str
    zone: str
    device: str
    command: str
    payload: str
    outcome: str
    error: str | None
    reason: str | None
    # Auftrag 8b: whether this row is a real send attempt (`"befehl"`, the only
    # kind that existed before this field) or a Notbetrieb decision carried
    # over from `actuator_decision` without its own send attempt (`"entscheidung"`,
    # e.g. "bewusst nicht gesendet"/Übergabe/Rückstellung) -- see
    # `domain/device_commands.py::list_commands`. Clearly marked, same shape in
    # the Svelte UI (`/ui-api`) and here.
    entry_kind: str
    simulated: bool


class ActuatorEmergencyResponse(BaseModel):
    """One actuator assignment's current Notbetrieb state -- part of
    `GET /api/v1/zones/{id}/emergency-state` (Auftrag 8b item 3)."""

    device_id: int
    device_name: str
    kind: str
    phase: str | None
    phase_deadline_at: datetime | None
    on_seconds: int | None
    off_seconds: int | None
    cycle_source: str | None
    handover_attempted: bool
    handover_result: str | None
    handover_status_text: str
    restore_attempted: bool
    restore_result: str | None
    restore_status_text: str


class SourceComparisonResponse(BaseModel):
    """Ersatzquelle<->Wandfühler-Vergleich je Thermostat (Entscheidung R2)."""

    device_id: int
    device_name: str
    sample_count: int
    mean_deviation_k: Decimal | None
    suggested_offset_text: str | None


class EmergencyStateResponse(BaseModel):
    """`GET /api/v1/zones/{id}/emergency-state` -- read-only, `zone.read`,
    same zone isolation as every other per-zone endpoint (`_visible_zone`)."""

    zone_id: int
    zone_name: str
    stage: str
    stage_label: str
    episode_id: int | None
    failure_started_at: datetime | None
    active_source_device_id: int | None
    active_source_device_name: str | None
    source_measured_at: datetime | None
    sensor_timeout_seconds: int | None
    recovery_started_at: datetime | None
    recovery_sample_count: int
    recovery_samples: int | None
    emergency_setpoint_c: Decimal | None
    outdoor_c: Decimal | None
    outdoor_status: str | None
    banner_headline: str | None
    banner_detail: str | None
    actuators: list[ActuatorEmergencyResponse]
    comparisons: list[SourceComparisonResponse]


class TokenResponse(BaseModel):
    id: int
    name: str
    prefix: str
    user_id: int
    expires_at: datetime | None


class CreateOverride(BaseModel):
    # The numbers live in the domain; here only so they show up in the OpenAPI
    # description. Rejecting is done by the domain.
    temperature_c: Decimal = Field(
        ge=MINIMUM_TEMPERATURE_C, le=MAXIMUM_TEMPERATURE_C, decimal_places=1
    )
    duration_minutes: int | None = Field(default=None, gt=0)
    until_next_switch: bool = False


class OverrideResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    zone_id: int
    temperature_c: Decimal | None
    starts_at: datetime
    ends_at: datetime | None
    cancelled_at: datetime | None


class CreateVacation(BaseModel):
    """Local calendar dates, inclusive on both ends -- see `create_vacation()`'s
    docstring for why: `domain.schedule` converts them to UTC instants through
    `local_day_start_utc`, using the plant's configured timezone, the same
    conversion the rest of the project already relies on for a local day's
    boundary.
    """

    start_date: date
    end_date: date
    setback_temperature_c: Decimal = Field(
        ge=MINIMUM_TEMPERATURE_C, le=MAXIMUM_TEMPERATURE_C, decimal_places=1
    )


class VacationResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    starts_at: datetime
    ends_at: datetime
    setback_temperature_c: Decimal
    cancelled_at: datetime | None


class BoostResponse(BaseModel):
    """What the pulled-forward schedule point achieved.

    The mode is included, not just the temperature: "18.0 °C until 22:00" doesn't say
    *why* -- "night, pulled forward until 22:00" does.
    """

    zone_id: int
    mode_code: str
    temperature_c: Decimal
    gilt_bis: datetime


class WriteParameter(BaseModel):
    """A single control parameter.

    The limits live in the domain (`domain/zone_settings.PARAMETERS`) and are checked
    there. Here only says that a number is expected -- a second pair of limits at this
    spot would have fallen behind on the next change.
    """

    value: Decimal


class ControlResponse(BaseModel):
    """The plant's operating state along with the defaults every zone inherits from."""

    control_armed: bool
    timezone: str
    polling_interval_seconds: int
    shadow_interval_seconds: int
    default_hysteresis_k: Decimal
    default_min_on_seconds: int
    default_min_off_seconds: int
    default_sensor_timeout_seconds: int
    default_window_resume_delay_seconds: int
    stuck_reading_hours: int
    measurement_retention_days: int
    shadow_decision_retention_days: int
    command_log_retention_days: int
    command_log_max_mb: int
    session_lifetime_seconds: int
    default_solar_setback_max_k: Decimal
    solar_setback_lookahead_hours: int
    assumed_relay_lifetime_operations: int
    solar_forecast_enabled: bool
    solar_forecast_latitude: Decimal | None
    solar_forecast_longitude: Decimal | None


class SetArmed(BaseModel):
    """`reason` is required when arming and optional when disarming --
    the check for that lives in the domain, not here, so it's the same for
    all three adapters."""

    armed: bool
    reason: str = ""


class WriteControl(BaseModel):
    """The global defaults. The domain checks the limits: a `Field(ge=..., le=...)`
    here would be a second version of the same numbers, and two versions drift
    apart."""

    timezone: str = Field(min_length=1, max_length=64)
    polling_interval_seconds: int
    shadow_interval_seconds: int
    default_hysteresis_k: Decimal
    default_min_on_seconds: int
    default_min_off_seconds: int
    default_sensor_timeout_seconds: int
    default_window_resume_delay_seconds: int
    stuck_reading_hours: int
    measurement_retention_days: int
    shadow_decision_retention_days: int
    command_log_retention_days: int
    command_log_max_mb: int
    session_lifetime_seconds: int
    default_solar_setback_max_k: Decimal
    solar_setback_lookahead_hours: int
    assumed_relay_lifetime_operations: int


class CurvePointResponse(BaseModel):
    outdoor_c: Decimal
    on_seconds: int
    off_seconds: int


class WriteCurvePoint(BaseModel):
    """One row of the Außenkennlinie. The domain checks bounds, order and the
    single warm-end on_seconds==0 point -- a `Field` here would be a second,
    drifting copy of those rules (Grundsatz 6)."""

    outdoor_c: Decimal
    on_seconds: int
    off_seconds: int


class SensorFailureDefaultsResponse(BaseModel):
    """Anlagenweites Notbetriebsprofil (Auftrag 8a Punkt 2) plus Notsollwert."""

    profile_id: int
    profile_name: str
    fixed_on_seconds: int
    fixed_off_seconds: int
    recovery_seconds: int
    recovery_samples: int
    warm_restart_hysteresis_k: Decimal
    curve_points: list[CurvePointResponse]
    emergency_setpoint_c: Decimal


class WriteSensorFailureDefaults(BaseModel):
    """`profile_name` is optional: omitted, the resolved profile keeps its current
    name -- only its timing/curve fields and the plant-wide Notsollwert change."""

    profile_name: str | None = None
    fixed_on_seconds: int
    fixed_off_seconds: int
    recovery_seconds: int
    recovery_samples: int
    warm_restart_hysteresis_k: Decimal
    curve_points: list[WriteCurvePoint] = Field(default_factory=list)
    emergency_setpoint_c: Decimal


class BackupOffsetResponse(BaseModel):
    zone_device_id: int
    device_name: str
    temperature_backup_offset_k: Decimal


class ZoneSensorFailureResponse(BaseModel):
    """Wirksame und eigene Notbetriebs-Einstellungen einer Zone (Auftrag 8a Punkt 3),
    inklusive der Ausgleichswerte ihrer Thermostat-Aktor-Zuordnungen."""

    enabled: bool
    profile_id: int | None
    effective_profile_id: int
    profile_source: str
    emergency_setpoint_c: Decimal | None
    effective_emergency_setpoint_c: Decimal
    setpoint_source: str
    backup_offsets: list[BackupOffsetResponse]


class WriteZoneSensorFailure(BaseModel):
    enabled: bool
    profile_id: int | None = None
    emergency_setpoint_c: Decimal | None = None
    # Zuordnungs-ID -> Ausgleichswert (K); `null` setzt auf "kein Ausgleich"
    # zurück. `None` (Feld ganz fehlt) heißt "unverändert" -- wer Grundsatz 1
    # ernst nimmt, darf eine fremde Zuordnung nicht versehentlich mitlöschen, nur
    # weil sie nicht im Formular stand.
    backup_offsets: dict[int, Decimal | None] | None = None


class MoveSchedulePoint(BaseModel):
    weekday: int = Field(ge=1, le=7)
    minute_of_day: int = Field(ge=0, le=1439)


class WriteSolarLocation(BaseModel):
    """Switch and location for the solar forecast.

    Separate from `WriteControl` for the same reason the domain keeps
    `save_solar_location` apart from `save_settings`: those are bounded numbers with a
    global default, this is a location that has none. The coordinates are text so the
    domain performs the check -- a `Field(ge=-90, le=90)` here would be a second
    version of the same limits, and two versions drift apart.
    """

    enabled: bool
    latitude: str = ""
    longitude: str = ""


class WritePiIntegral(BaseModel):
    """Gewünschter I-Anteil. Form und Bereich (0 bis 1) prüft die Domäne, für alle
    Schnittstellen gleich (`domain/pi_intervention.check_value`)."""

    value: Any = None


class PiPendingResponse(BaseModel):
    reason: str  # manuell_reset | manuell_gesetzt
    integral: Decimal


class PiLastResetResponse(BaseModel):
    at: datetime
    reason: str | None


class PiStateResponse(BaseModel):
    """I-Anteil eines Raums. `pending` ist ein angeforderter Eingriff, den erst der nächste
    Regelzyklus übernimmt; `integral` bleibt bis dahin der bisherige Wert."""

    zone_id: int
    enabled: bool
    integral: Decimal | None
    pending: PiPendingResponse | None
    last_reset: PiLastResetResponse | None


class MeterPointResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    kind: str
    unit: str
    zone_id: int | None
    zone_name: str | None
    removed: bool
    meter_number: str | None
    installed_at: datetime | None
    reception: str = Field(description="good, weak or none")
    last_received_at: datetime | None
    counter_went_down: bool
    # Empty without `meter.read` for this point.
    consumption_visible: bool
    reading: Decimal | None
    continuous_flow: bool | None
    flow_alert: bool | None


class MeterBucketResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    start: str
    consumption: Decimal | None
    estimated: bool


class MeterConsumptionResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    point_id: int
    period: str
    start: date
    end: date
    unit: str
    total: Decimal | None = Field(description="null: no values, which is not zero")
    estimated: bool
    buckets: list[MeterBucketResponse]
    last_received_at: datetime | None


class AcknowledgeFlow(BaseModel):
    model_config = ConfigDict(extra="forbid")

    answer: str = Field(description="all_ok or remind_tomorrow")


class DiscoveredMeterResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    meter_number: str
    kind: str
    received_at: datetime | None
    reception: str


class AdoptMeter(BaseModel):
    model_config = ConfigDict(extra="forbid")

    discovered_id: str
    name: str
    zone_id: int | None = None
    start_value: Decimal | None = None


class UpdateMeterPoint(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    zone_id: int | None


class ReplaceMeter(BaseModel):
    model_config = ConfigDict(extra="forbid")

    discovered_id: str
    end_value: Decimal
    start_value: Decimal | None = None
    at: datetime | None = None


class MeterSettingsBody(BaseModel):
    model_config = ConfigDict(extra="forbid", from_attributes=True)

    flow_alert_enabled: bool
    flow_alert_hours: int
    cutoff_month: int
    cutoff_day: int
    reading_retention_days: int
    day_retention_days: int
