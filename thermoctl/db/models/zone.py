from decimal import Decimal

from sqlalchemy import Boolean, CheckConstraint, ForeignKey, Integer, Numeric, String, text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from thermoctl.db.base import Base, TimestampMixin
from thermoctl.db.models.lookup import OperatingMode


class SetpointMode(Base):
    """Freely creatable setpoint mode: day, night, frost protection, vacation, …

    Which mode is frost protection is stated exclusively in
    `setting.frost_protection_mode_id` and not additionally here — two sources for the
    same fact drift apart.
    """

    __tablename__ = "setpoint_mode"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    code: Mapped[str] = mapped_column(String(32), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(64), nullable=False)
    sort_order: Mapped[int] = mapped_column(Integer, default=0, nullable=False)

    is_builtin: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)


class Zone(TimestampMixin, Base):
    """Replaces `rooms` and `thermostate` together.

    The six control parameters are nullable: empty means 'global default from
    `setting`'. This way every value lives in exactly one place.
    """

    __tablename__ = "zone"
    __table_args__ = (
        CheckConstraint(
            "solar_gain_factor BETWEEN 0 AND 1", name="solar_gain_faktor_0_bis_1"
        ),
        # Schrittprüfung ohne `%` auf dem Produkt: SQLite rechnet mit Gleitkomma, und
        # `1.15 * 100` ist dort 114.99999..., das `%` auf 114 abschneidet -- ein gültiger
        # Kp-Wert über 0,5 würde abgelehnt. Gerundet und mit Toleranz verglichen, gilt
        # dieselbe Regel auf SQLite und MariaDB.
        CheckConstraint(
            "pi_gain_per_k BETWEEN 0.05 AND 3.00 "
            "AND ABS(pi_gain_per_k * 20 - ROUND(pi_gain_per_k * 20)) < 0.000001",
            name="pi_gain_per_k_bereich_und_schritt",
        ),
        CheckConstraint(
            "pi_integral_time_minutes BETWEEN 60 AND 720 "
            "AND pi_integral_time_minutes % 30 = 0",
            name="pi_integral_time_bereich_und_schritt",
        ),
        CheckConstraint(
            "pi_min_on_seconds BETWEEN 60 AND 300 AND pi_min_on_seconds % 30 = 0",
            name="pi_min_on_bereich_und_schritt",
        ),
        CheckConstraint(
            "pi_min_off_seconds BETWEEN 60 AND 300 AND pi_min_off_seconds % 30 = 0",
            name="pi_min_off_bereich_und_schritt",
        ),
        CheckConstraint(
            "pi_surplus_decay_factor BETWEEN 0 AND 1 "
            "AND ABS(pi_surplus_decay_factor * 20 - ROUND(pi_surplus_decay_factor * 20)) "
            "< 0.000001",
            name="pi_surplus_decay_bereich_und_schritt",
        ),
        CheckConstraint(
            "pi_integral_separation_k BETWEEN 0 AND 2 "
            "AND ABS(pi_integral_separation_k * 10 - ROUND(pi_integral_separation_k * 10)) "
            "< 0.000001",
            name="pi_integral_separation_bereich_und_schritt",
        ),
        CheckConstraint(
            "pi_feedforward_gain BETWEEN 0.005 AND 0.050 "
            "AND ABS(pi_feedforward_gain * 1000 - ROUND(pi_feedforward_gain * 1000)) "
            "< 0.000001",
            name="pi_feedforward_gain_bereich_und_schritt",
        ),
        CheckConstraint(
            "pi_feedforward_smoothing_hours BETWEEN 1 AND 12",
            name="pi_feedforward_smoothing_bereich",
        ),
        {"sqlite_autoincrement": True},
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    # Notbetrieb bei Sensorausfall: a newly created zone starts with it ON
    # (decision of the project owner, 0.11.0). The ORM default is the single
    # source for every creation path (domain, web, REST, MCP, setup). The
    # `server_default` stays "0" on purpose: changing it would need a table
    # rebuild under SQLite (zone is referenced by many foreign keys) for no
    # gain -- no code path inserts a zone without going through the ORM, and
    # migration `d4a81c6e5b29` switched the existing rows on explicitly.
    sensor_failure_enabled: Mapped[bool] = mapped_column(
        Boolean, default=True, server_default=text("0"), nullable=False
    )
    sensor_failure_profile_id: Mapped[int | None] = mapped_column(
        ForeignKey("sensor_failure_profile.id", ondelete="SET NULL")
    )
    sensor_failure_emergency_setpoint_c: Mapped[Decimal | None] = mapped_column(Numeric(5, 2))

    name: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    display_name: Mapped[str] = mapped_column(String(128), nullable=False)
    operating_mode_id: Mapped[int] = mapped_column(
        ForeignKey("operating_mode.id"), nullable=False
    )
    sort_order: Mapped[int] = mapped_column(Integer, default=0, nullable=False)

    operating_mode: Mapped[OperatingMode] = relationship(lazy="joined")

    hysteresis_k: Mapped[Decimal | None] = mapped_column(Numeric(6, 4), nullable=True)
    min_on_seconds: Mapped[int | None] = mapped_column(Integer, nullable=True)
    min_off_seconds: Mapped[int | None] = mapped_column(Integer, nullable=True)
    sensor_timeout_seconds: Mapped[int | None] = mapped_column(Integer, nullable=True)
    temperature_offset_k: Mapped[Decimal | None] = mapped_column(Numeric(4, 2), nullable=True)
    window_resume_delay_seconds: Mapped[int | None] = mapped_column(Integer, nullable=True)

    # Whether this zone derives a virtual window contact from its own temperature
    # history when it has no window contact assigned at all
    # (`services/ingest.py::_window_open`, `domain.window_temperature_drop`).
    # Default off (project owner's explicit decision): a real contact is a
    # measurement, this is a guess from a handful of readings, and the operator
    # decides per zone whether that trade-off is worth it. Deliberately its own
    # plain column, not one of the six nullable "inherits the global default"
    # fields above and not part of `ControlParameters` in `domain/zone_settings.py`
    # -- the thresholds it uses (`setting.window_temp_drop_*`) are
    # anlagenweit with no per-zone override, and `ControlParameters` is echoed
    # verbatim onto REST
    # (`api/routes.py::ControlParametersResponse(**control_parameters(...).__dict__)`),
    # which this switch must never reach (task instruction: nothing new about the
    # window in REST, MCP, or Homebridge).
    window_temp_drop_detection_enabled: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=text("false"), nullable=False
    )

    # Whether fault notices about this zone (sensor, Notbetrieb, stuck reading,
    # forgotten window, failed switching command) are delivered over the webhook.
    # Default on: existing zones keep the behaviour they always had. Only the
    # *delivery* is affected -- the fault stays visible in the interface, the audit
    # trail and the Home Assistant problem sensor (`domain/fault_notice.py`,
    # `services/notice_routing.py`). Plant-wide faults and tenant reports ignore it.
    fault_notifications_enabled: Mapped[bool] = mapped_column(
        Boolean, default=True, server_default=text("true"), nullable=False
    )

    # How strongly this zone profits from sunshine, 0 (not at all, e.g. a north-facing
    # room) to 1 (strongly, e.g. a room with roof windows). Default 0 -- off, like the
    # rest of the solar setback feature until an operator explicitly configures it.
    # Not nullable and not inherited from a global default like the six fields above:
    # there is no meaningful installation-wide default for "how sunny is this room".
    solar_gain_factor: Mapped[Decimal] = mapped_column(
        Numeric(3, 2), default=Decimal("0"), server_default=text("0"), nullable=False
    )
    # The zone's own cap on the setback in Kelvin -- nullable and inherited exactly
    # like the six control parameters in `ControlParameters` above: empty means
    # `setting.default_solar_setback_max_k`.
    solar_setback_max_k: Mapped[Decimal | None] = mapped_column(Numeric(3, 1), nullable=True)
    valve_protection_enabled: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=text("false"), nullable=False
    )
    valve_protection_interval_days: Mapped[int] = mapped_column(
        Integer, default=30, server_default=text("30"), nullable=False
    )
    valve_protection_duration_minutes: Mapped[int] = mapped_column(
        Integer, default=10, server_default=text("10"), nullable=False
    )

    # PI is deliberately zone-specific and does not inherit global defaults. The
    # switch stays absent from every adapter until the complete controller, fallback
    # and diagnostic path is connected in a later implementation step.
    pi_enabled: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=text("false"), nullable=False
    )
    pi_gain_per_k: Mapped[Decimal] = mapped_column(
        Numeric(3, 2), default=Decimal("0.25"), server_default=text("0.25"), nullable=False
    )
    pi_integral_time_minutes: Mapped[int] = mapped_column(
        Integer, default=180, server_default=text("180"), nullable=False
    )
    pi_min_on_seconds: Mapped[int] = mapped_column(
        Integer, default=60, server_default=text("60"), nullable=False
    )
    pi_min_off_seconds: Mapped[int] = mapped_column(
        Integer, default=60, server_default=text("60"), nullable=False
    )
    # PI-Erweiterungen (Beta), jeweils mit dem Vorgabewert, der das bisherige Verhalten
    # lässt: Abbau des Integralanteils bei Überschuss unverändert (Faktor 1), keine
    # Integraltrennung (0 K), keine Vorsteuerung. Die Spalten sind breiter als der Schritt
    # (z. B. 4 Nachkommastellen bei Schritt 0,001), damit die Datenbank einen Wert
    # neben dem Raster auch ablehnen kann, statt ihn still zu runden.
    pi_surplus_decay_factor: Mapped[Decimal] = mapped_column(
        Numeric(3, 2), default=Decimal("1.00"), server_default=text("1.00"), nullable=False
    )
    pi_integral_separation_k: Mapped[Decimal] = mapped_column(
        Numeric(4, 2), default=Decimal("0.00"), server_default=text("0.00"), nullable=False
    )
    pi_feedforward_enabled: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=text("false"), nullable=False
    )
    pi_feedforward_gain: Mapped[Decimal] = mapped_column(
        Numeric(5, 4), default=Decimal("0.0200"), server_default=text("0.0200"), nullable=False
    )
    pi_feedforward_smoothing_hours: Mapped[int] = mapped_column(
        Integer, default=3, server_default=text("3"), nullable=False
    )
    # Impulsschutz (Karte 87E5B330): kein Impuls ab Ist >= Soll + 0,1 K, aktueller
    # Tastgrad statt des eingefrorenen, Impulsstart erst bei gedeckter Mindestlänge.
    # Ab Werk aus wie die Erweiterungen oben (bisheriges Verhalten); je Zone einschaltbar.
    pi_pulse_guard_enabled: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=text("false"), nullable=False
    )


class ZoneSetpoint(Base):
    __tablename__ = "zone_setpoint"

    zone_id: Mapped[int] = mapped_column(
        ForeignKey("zone.id", ondelete="CASCADE"), primary_key=True
    )
    setpoint_mode_id: Mapped[int] = mapped_column(
        ForeignKey("setpoint_mode.id"), primary_key=True
    )
    temperature_c: Mapped[Decimal] = mapped_column(Numeric(4, 1), nullable=False)
