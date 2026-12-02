from datetime import datetime
from decimal import Decimal

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    false,
    text,
)
from sqlalchemy.dialects import mysql
from sqlalchemy.orm import Mapped, mapped_column

from thermoctl.db.base import Base


class ZoneState(Base):
    """The most recently derived zone state, used for decisions."""

    __tablename__ = "zone_state"
    __table_args__ = (
        CheckConstraint("pi_integral BETWEEN 0 AND 1", name="pi_integral_0_bis_1"),
        CheckConstraint(
            "pi_window_duty IS NULL OR pi_window_duty BETWEEN 0 AND 1",
            name="pi_window_duty_0_bis_1",
        ),
        CheckConstraint(
            "pi_time_balance_seconds BETWEEN -900 AND 900",
            name="pi_time_balance_minus_900_bis_900",
        ),
    )

    zone_id: Mapped[int] = mapped_column(
        ForeignKey("zone.id", ondelete="CASCADE"), primary_key=True
    )
    temperature_c: Mapped[Decimal | None] = mapped_column(Numeric(5, 2), nullable=True)
    measured_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    sensor_status_id: Mapped[int] = mapped_column(ForeignKey("sensor_status.id"), nullable=False)
    # Independent of `sensor_status_id` above -- `decide()` in `domain/control_decision.py`
    # never reads this column, and never will: the project owner's explicit decision
    # is "melden, aber weiterregeln". Only ever computed while `sensor_status_id`
    # reads `ok` (`services/ingest.py::advance_zone_state`) -- a zone without a
    # reading, or with a stale one, already has its own established indicator and is
    # not a case for this one.
    sensor_stuck: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=false(), nullable=False
    )
    # Effective window state for control and alarms. A virtual contact needs
    # a usable room temperature and an elapsed heating-off delay.
    window_open: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    # The alarm counts from when the window becomes effective. An unknown real
    # contact preserves its existing clock until closure is confirmed.
    window_open_since: Mapped[datetime | None] = mapped_column(
        DateTime().with_variant(mysql.DATETIME(fsp=6), "mysql", "mariadb"), nullable=True
    )
    # Tri-state, not `bool`: `None` is "unknown" (the outdoor reading is currently
    # not trustworthy -- no source configured, or stale) and must never be read as
    # either "alarm" or "all clear". See `domain.window_alarm.window_alarm_state`
    # and `domain.fault_notice.window_alarm_notice`. The alarm itself is for
    # notification. `decide()` in `domain/control_decision.py` uses window_open.
    window_alarm: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    # Before this cycle's judgement, the last non-unknown alarm. Preserved across
    # restarts so a confirmed recovery after a measurement gap still sends an all-clear.
    window_alarm_previous_known: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    # Virtual contact for MQTT and the UI. Its opening may precede window_open.
    window_open_by_temperature: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=false(), nullable=False
    )
    # Opening timestamp of the virtual contact, independent of window_open_since.
    window_virtual_since: Mapped[datetime | None] = mapped_column(
        DateTime().with_variant(mysql.DATETIME(fsp=6), "mysql", "mariadb"), nullable=True
    )
    # Recovery closed the virtual contact. Still-relevant history needs a fresh drop since here.
    window_temp_drop_recovered_at: Mapped[datetime | None] = mapped_column(
        DateTime().with_variant(mysql.DATETIME(fsp=6), "mysql", "mariadb"), nullable=True
    )
    # A timeout closes the virtual contact and blocks new detection until here.
    window_temp_drop_silence_until: Mapped[datetime | None] = mapped_column(
        DateTime().with_variant(mysql.DATETIME(fsp=6), "mysql", "mariadb"), nullable=True
    )
    updated_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    last_regular_heat_at: Mapped[datetime | None] = mapped_column(
        DateTime().with_variant(mysql.DATETIME(fsp=6), "mysql", "mariadb"), nullable=True
    )
    regular_heat_history_compacted: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=false(), nullable=False
    )
    valve_protection_started_at: Mapped[datetime | None] = mapped_column(
        DateTime().with_variant(mysql.DATETIME(fsp=6), "mysql", "mariadb"), nullable=True
    )
    last_valve_protection_at: Mapped[datetime | None] = mapped_column(
        DateTime().with_variant(mysql.DATETIME(fsp=6), "mysql", "mariadb"), nullable=True
    )
    # Durable PI controller state. Unlike `shadow_decision`, this row is not subject
    # to retention and therefore remains the single source for the next cycle.
    pi_integral: Mapped[Decimal] = mapped_column(
        Numeric(12, 6), default=Decimal("0"), server_default=text("0"), nullable=False
    )
    pi_last_evaluated_at: Mapped[datetime | None] = mapped_column(
        DateTime().with_variant(mysql.DATETIME(fsp=6), "mysql", "mariadb"), nullable=True
    )
    pi_setpoint_context_key: Mapped[str | None] = mapped_column(String(255), nullable=True)
    pi_last_control_armed: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    pi_window_started_at: Mapped[datetime | None] = mapped_column(
        DateTime().with_variant(mysql.DATETIME(fsp=6), "mysql", "mariadb"), nullable=True
    )
    pi_window_duty: Mapped[Decimal | None] = mapped_column(
        Numeric(12, 6), nullable=True
    )
    pi_time_balance_seconds: Mapped[Decimal] = mapped_column(
        Numeric(12, 6), default=Decimal("0"), server_default=text("0"), nullable=False
    )
    pi_last_switch_at: Mapped[datetime | None] = mapped_column(
        DateTime().with_variant(mysql.DATETIME(fsp=6), "mysql", "mariadb"), nullable=True
    )
    pi_last_switch_heating: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    pi_awaiting_boundary_until: Mapped[datetime | None] = mapped_column(
        DateTime().with_variant(mysql.DATETIME(fsp=6), "mysql", "mariadb"), nullable=True
    )
    # Also carries the reason of a visible fallback; both cases neutralise the same
    # PI state and section 5 deliberately asks for one last-reason marker.
    pi_last_reset_reason: Mapped[str | None] = mapped_column(String(64), nullable=True)


class PiManualRequest(Base):
    """Vorgemerkter manueller Eingriff in den I-Anteil (`domain/pi_intervention`).

    Weboberfläche, REST und MCP **fügen nur ein**; der nächste Regelzyklus nimmt je Raum die
    jüngste Zeile und löscht alle, die er gesehen hat. Bewusst eine eigene Tabelle statt Spalten
    in `zone_state`: Der Regelzyklus ist eine Transaktion über alle Räume, und MariaDB mit
    Snapshot-Isolation bricht sie ab (Fehler 1020), wenn sie eine Zeile schreibt, die seit ihrem
    Snapshot jemand anderes geändert hat. Hier schreiben beide Seiten nie dieselbe Zeile.
    """

    __tablename__ = "pi_manual_request"
    __table_args__ = (
        CheckConstraint("integral BETWEEN 0 AND 1", name="integral_0_bis_1"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    zone_id: Mapped[int] = mapped_column(
        ForeignKey("zone.id", ondelete="CASCADE"), nullable=False, index=True
    )
    reason: Mapped[str] = mapped_column(String(64), nullable=False)  # manuell_reset/_gesetzt
    integral: Mapped[Decimal] = mapped_column(Numeric(12, 6), nullable=False)
    requested_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)


class ShadowDecision(Base):
    """Traceable result of a single shadow cycle."""

    __tablename__ = "shadow_decision"
    __table_args__ = (
        Index(
            "ix_shadow_decision_retention",
            "decided_at",
            "id",
        ),
        Index(
            "ix_shadow_decision_zone_decided_id",
            "zone_id",
            "decided_at",
            "id",
        ),
        # Für `services/shadow_run.py::_previous_state`: "neueste Zeile der Zone mit dem
        # anderen `would_heat`" bzw. "neuester Rückkehr-Marker der Zone" sind Einzelzugriffe
        # (Schlüsselsuche) statt eines Durchlaufs durch die ganze Historie der Zone.
        # Für `domain/pi_view.last_reset`: "neueste Zeile der Zone, in der der I-Anteil
        # zurückgesetzt wurde" -- ohne Index ein Durchlauf durch die ganze Historie, wenn
        # es nie einen Reset gab, und das bei jedem Abruf der Raumliste.
        Index(
            "ix_shadow_decision_zone_integrator_decided",
            "zone_id",
            "pi_integrator_action",
            "decided_at",
        ),
        Index(
            "ix_shadow_decision_zone_heat_decided_id",
            "zone_id",
            "would_heat",
            "decided_at",
            "id",
        ),
        Index(
            "ix_shadow_decision_zone_outcome_decided_id",
            "zone_id",
            "outcome_code",
            "decided_at",
            "id",
        ),
        # Für das Schaltprotokoll (`domain/solar_setback_log.py`): findet ohne Tabellenscan,
        # welche Zonen überhaupt je eine Sonnenabsenkung hatten und von wann bis wann.
        # `solar_setback_k` ist fast überall NULL; ein Index mit dieser Spalte vorn macht
        # "gibt es welche?" zu einem Bereichszugriff auf die wenigen Zeilen mit Wert.
        Index(
            "ix_shadow_decision_solar_setback",
            "solar_setback_k",
            "zone_id",
            "decided_at",
        ),
        CheckConstraint(
            "pi_integral_before IS NULL OR pi_integral_before BETWEEN 0 AND 1",
            name="pi_integral_before_0_bis_1",
        ),
        CheckConstraint(
            "pi_integral_after IS NULL OR pi_integral_after BETWEEN 0 AND 1",
            name="pi_integral_after_0_bis_1",
        ),
        CheckConstraint(
            "pi_raw_duty IS NULL OR pi_raw_duty BETWEEN 0 AND 1",
            name="pi_raw_duty_0_bis_1",
        ),
        CheckConstraint(
            "pi_frozen_duty IS NULL OR pi_frozen_duty BETWEEN 0 AND 1",
            name="pi_frozen_duty_0_bis_1",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    decided_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    # CASCADE as with all other zone relationships. The shadow log is operational data
    # of a zone; if it is deleted, the log loses its reference. That the zone was
    # deleted is recorded in the audit log — that is the record meant to persist, and
    # it does not depend on the zone.
    zone_id: Mapped[int] = mapped_column(
        ForeignKey("zone.id", ondelete="CASCADE"), nullable=False
    )
    temperature_c: Mapped[Decimal | None] = mapped_column(Numeric(5, 2), nullable=True)
    setpoint_c: Mapped[Decimal | None] = mapped_column(Numeric(5, 2), nullable=True)
    # Protokolltext für Grundsatz 5 (Debuggbarkeit), keine fachliche Datenmodellspalte
    # -- daher `Text` statt einer willkürlichen Obergrenze. War `String(255)`, bis ein
    # frei benennbarer Zeitplan-Modus zusammen mit Sonnenabsenkung, der Fensterausnahme
    # für Frostschutz und dem PI-Zusatz gemessen über 400 Zeichen erreichte (Migration
    # `c1a4e9d872b3`).
    setpoint_reason: Mapped[str] = mapped_column(Text, nullable=False)
    # Die Sonnenabsenkung als eigene Angabe statt nur im Fließtext von `setpoint_reason`:
    # der Sollwert vor der Absenkung (immer, wenn ein Sollwert vorlag) und die
    # angewandte Absenkung in Kelvin (nur bei greifender Absenkung, sonst NULL). Zeilen
    # aus der Zeit davor bleiben NULL -- sie werden bewusst nicht aus dem Text geraten.
    scheduled_setpoint_c: Mapped[Decimal | None] = mapped_column(Numeric(5, 2), nullable=True)
    solar_setback_k: Mapped[Decimal | None] = mapped_column(Numeric(4, 1), nullable=True)
    would_heat: Mapped[bool] = mapped_column(Boolean, nullable=False)
    previous_would_heat: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    outcome_code: Mapped[str] = mapped_column(String(32), nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    # Structured PI diagnostics are snapshots only. The durable values that feed the
    # next decision live above in `zone_state` and cannot disappear with retention.
    requested_controller: Mapped[str] = mapped_column(
        String(32), default="hysteresis", server_default=text("'hysteresis'"), nullable=False
    )
    effective_controller: Mapped[str] = mapped_column(
        String(32), default="hysteresis", server_default=text("'hysteresis'"), nullable=False
    )
    controller_fallback_reason: Mapped[str | None] = mapped_column(
        String(64), nullable=True
    )
    pi_error_k: Mapped[Decimal | None] = mapped_column(Numeric(12, 6), nullable=True)
    pi_proportional_term: Mapped[Decimal | None] = mapped_column(
        Numeric(12, 6), nullable=True
    )
    pi_integral_before: Mapped[Decimal | None] = mapped_column(
        Numeric(12, 6), nullable=True
    )
    pi_integral_after: Mapped[Decimal | None] = mapped_column(
        Numeric(12, 6), nullable=True
    )
    pi_raw_duty: Mapped[Decimal | None] = mapped_column(Numeric(12, 6), nullable=True)
    pi_frozen_duty: Mapped[Decimal | None] = mapped_column(Numeric(12, 6), nullable=True)
    pi_window_started_at: Mapped[datetime | None] = mapped_column(
        DateTime().with_variant(mysql.DATETIME(fsp=6), "mysql", "mariadb"), nullable=True
    )
    pi_time_balance_before_seconds: Mapped[Decimal | None] = mapped_column(
        Numeric(12, 6), nullable=True
    )
    pi_time_balance_after_seconds: Mapped[Decimal | None] = mapped_column(
        Numeric(12, 6), nullable=True
    )
    pi_state_runtime_seconds: Mapped[Decimal | None] = mapped_column(
        Numeric(12, 6), nullable=True
    )
    pi_integrator_action: Mapped[str | None] = mapped_column(String(32), nullable=True)
    pi_min_duration_decision: Mapped[str | None] = mapped_column(String(64), nullable=True)
    pi_reset_reason: Mapped[str | None] = mapped_column(String(64), nullable=True)
    pi_candidate_would_heat: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    # Beitrag der Außentemperatur-Vorsteuerung zum Tastgrad dieser Entscheidung
    # (0 bei abgeschalteter Vorsteuerung, NULL ohne PI).
    pi_feedforward_duty: Mapped[Decimal | None] = mapped_column(Numeric(12, 6), nullable=True)


class DeviceCommand(Base):
    """Every command actually sent towards -- or deliberately withheld from -- an
    actuator: when, to which device and zone, what payload, with what outcome, and
    why the regulation wanted it.

    `shadow_decision` says what the control loop *decided*. `audit_event` says what
    a *person* did. Neither says what really left the service towards a device --
    this table does. Once the plant is armed, this is the only place that stays
    answerable for what happened at a real actuator, possibly weeks later.

    **Deliberately not `ondelete="CASCADE"` like `shadow_decision`.** That table is
    operational data of a zone and may disappear with it -- that the zone was
    deleted is recorded in the audit log instead. This table plays the audit log's
    role for the physical side: what happened at a device should stay answerable
    even after the zone or the device that carried it out is later renamed or
    removed. `zone_id` and `device_id` therefore go `SET NULL` on deletion, and the
    name at the moment of sending is kept in `zone_name`/`device_name` so the row
    stays legible entirely on its own, independent of whether the referenced row
    still exists.
    """

    __tablename__ = "device_command"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    reason_code: Mapped[str | None] = mapped_column(String(64))
    episode_id: Mapped[int | None] = mapped_column(
        ForeignKey("sensor_failure_episode.id", ondelete="SET NULL")
    )
    actuator_decision_id: Mapped[int | None] = mapped_column(
        ForeignKey("actuator_decision.id", ondelete="SET NULL")
    )

    sent_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, index=True)
    source_id: Mapped[int] = mapped_column(ForeignKey("actor_source.id"), nullable=False)
    zone_id: Mapped[int | None] = mapped_column(
        ForeignKey("zone.id", ondelete="SET NULL"), nullable=True
    )
    zone_name: Mapped[str] = mapped_column(String(128), nullable=False)
    device_id: Mapped[int | None] = mapped_column(
        ForeignKey("device.id", ondelete="SET NULL"), nullable=True
    )
    device_name: Mapped[str] = mapped_column(String(128), nullable=False)
    # A short label, not a lookup: what a command is called is not a finite,
    # user-facing vocabulary the way an operating mode or an actor source is --
    # it grows with whatever adapters send next. Same reasoning as
    # `audit_event.action`, which is unconstrained for the same reason.
    command: Mapped[str] = mapped_column(String(64), nullable=False)
    payload: Mapped[str] = mapped_column(Text, nullable=False)
    outcome_id: Mapped[int] = mapped_column(ForeignKey("command_outcome.id"), nullable=False)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
