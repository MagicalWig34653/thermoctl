from datetime import datetime
from decimal import Decimal

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Integer,
    Numeric,
    String,
    Text,
    false,
    text,
    true,
)
from sqlalchemy.orm import Mapped, mapped_column

from thermoctl.db.base import Base, utcnow


class Setting(Base):
    """Exactly one row with typed columns — replaces the EAV table `heizung_conf`.

    A new setting is an Alembic migration instead of a string that only shows up as an
    error at runtime.
    """

    __tablename__ = "setting"
    __table_args__ = (
        CheckConstraint("id = 1", name="genau_eine_zeile"),
        # Wertemengen der Sollwertrad-Einstellungen (unten); die Grenzen stehen in
        # `domain.plant_settings.TEMPORARY_SETPOINT_LIMITS` und werden dort geprüft -- die
        # Datenbank hält sie nur ein zweites Mal, falls jemand an der Domäne vorbeischreibt.
        CheckConstraint(
            "temporary_setpoint_until_next_switch IN (0, 1)",
            name="temporary_setpoint_until_next_switch_wertemenge",
        ),
        CheckConstraint(
            "temporary_setpoint_minutes BETWEEN 5 AND 1440",
            name="temporary_setpoint_minutes_bereich",
        ),
    )

    # autoincrement=False is mandatory here, not cosmetic: MariaDB otherwise assigns
    # AUTO_INCREMENT and then forbids any CHECK constraint on the same column (error
    # 1901). It is the correct choice on the merits anyway — a table with exactly one
    # row does not need an automatically assigned key.
    id: Mapped[int] = mapped_column(
        Integer, primary_key=True, autoincrement=False, default=1
    )
    sensor_failure_default_profile_id: Mapped[int | None] = mapped_column(
        ForeignKey("sensor_failure_profile.id", ondelete="SET NULL")
    )
    sensor_failure_default_emergency_setpoint_c: Mapped[Decimal] = mapped_column(
        Numeric(5, 2), default=Decimal("20"), server_default=text("20"), nullable=False
    )

    # Water meters; ranges are checked in `services/meter_management.py`.
    meter_flow_alert_enabled: Mapped[bool] = mapped_column(
        Boolean, default=True, server_default=true(), nullable=False
    )
    meter_flow_alert_hours: Mapped[int] = mapped_column(
        Integer, default=6, server_default=text("6"), nullable=False
    )
    meter_cutoff_month: Mapped[int] = mapped_column(
        Integer, default=12, server_default=text("12"), nullable=False
    )
    meter_cutoff_day: Mapped[int] = mapped_column(
        Integer, default=31, server_default=text("31"), nullable=False
    )
    meter_reading_retention_days: Mapped[int] = mapped_column(
        Integer, default=30, server_default=text("30"), nullable=False
    )
    meter_day_retention_days: Mapped[int] = mapped_column(
        Integer, default=1095, server_default=text("1095"), nullable=False
    )

    timezone: Mapped[str] = mapped_column(String(64), default="Europe/Berlin", nullable=False)
    polling_interval_seconds: Mapped[int] = mapped_column(Integer, default=30, nullable=False)
    default_hysteresis_k: Mapped[Decimal] = mapped_column(
        Numeric(6, 4), default=Decimal("0.30"), nullable=False
    )
    default_min_on_seconds: Mapped[int] = mapped_column(Integer, default=300, nullable=False)
    default_min_off_seconds: Mapped[int] = mapped_column(Integer, default=300, nullable=False)
    default_sensor_timeout_seconds: Mapped[int] = mapped_column(
        Integer, default=1800, nullable=False
    )
    default_window_resume_delay_seconds: Mapped[int] = mapped_column(
        Integer, default=120, nullable=False
    )
    # How long a temperature reading may sit on exactly the same value before it
    # counts as suspiciously "festhängend" (`domain.fault.stuck_reading`) --
    # anlagenweit, no per-zone override, the same reach as `measurement_retention_days`
    # below. 12 hours by default: the one real occurrence that prompted this feature
    # ran for five hours in an unheated room at its thermal floor and was harmless
    # (see STATUS.md) -- a threshold has to clear that comfortably or every winter
    # night would false-alarm on exactly the rooms behaving correctly. Twelve hours
    # keeps a wide margin above that observed harmless case while still surfacing a
    # genuinely stuck sensor well within the same day, not after it has already been
    # wrong for a week.
    stuck_reading_hours: Mapped[int] = mapped_column(
        Integer, default=12, server_default=text("12"), nullable=False
    )
    frost_protection_mode_id: Mapped[int] = mapped_column(
        ForeignKey("setpoint_mode.id"), nullable=False
    )
    session_lifetime_seconds: Mapped[int] = mapped_column(
        Integer,
        default=1209600,
        nullable=False,  # 14 days
    )
    control_armed: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=false(), nullable=False
    )
    measurement_retention_days: Mapped[int] = mapped_column(
        Integer, default=30, server_default=text("30"), nullable=False
    )
    shadow_decision_retention_days: Mapped[int] = mapped_column(
        Integer, default=365, server_default=text("365"), nullable=False
    )
    # Schaltprotokoll (`device_command`): upper bounds for age and (estimated) size,
    # enforced by `services/retention.py`. Bounds in `domain.plant_settings.LIMITS`.
    command_log_retention_days: Mapped[int] = mapped_column(
        Integer, default=1095, server_default=text("1095"), nullable=False
    )
    command_log_max_mb: Mapped[int] = mapped_column(
        Integer, default=2048, server_default=text("2048"), nullable=False
    )
    shadow_interval_seconds: Mapped[int] = mapped_column(
        Integer, default=60, server_default=text("60"), nullable=False
    )
    # --- Aktiv-Bereitschafts-Verbund --------------------------------------------
    # How many control cycles the active instance may miss its renewal before a
    # standby takes over -- see `services/cluster.py`. The cycle length itself is
    # `shadow_interval_seconds` above; the two multiply into the actual timeout
    # (`cluster.takeover_timeout_seconds`). Five by the project owner's explicit
    # request, kept adjustable rather than a constant: a flaky network between the
    # database and the plant might need longer before a merely slow instance is
    # taken for a dead one.
    cluster_takeover_cycles: Mapped[int] = mapped_column(
        Integer, default=5, server_default=text("5"), nullable=False
    )
    # Replaces the module constant `domain.statistics.
    # DEFAULT_ASSUMED_RELAY_LIFETIME_OPERATIONS` as the number the relay-wear
    # statistic compares against. Still an explicitly replaceable assumption, not a
    # measurement -- see the reasoning next to that constant and the bounds in
    # `domain.plant_settings.LIMITS`.
    assumed_relay_lifetime_operations: Mapped[int] = mapped_column(
        Integer, default=500_000, server_default=text("500000"), nullable=False
    )
    # --- Befristete Übersteuerung am Sollwertrad ----------------------------------
    # Wie lange eine Übersteuerung gilt, die ein Gerät mit Sollwertrad (Matter-Brücke
    # über `command/temporary_setpoint`) setzt: 1 = bis zur nächsten Schaltung des
    # Zeitplans, 0 = feste Dauer von `temporary_setpoint_minutes`. Ein Ganzzahlwert mit
    # CHECK statt eines Textes oder einer Aufzählung (Grundsatz 3) und statt eines
    # Wahrheitswerts, weil die Regelvorgaben-Seite nur Zahlenfelder kennt. Die Minuten
    # sind zugleich die Ersatzfrist, wenn es keine nächste Schaltung gibt (Zone ohne
    # Zeitplan) -- die Übersteuerung ist nie unbefristet. Grenzen:
    # `domain.plant_settings.TEMPORARY_SETPOINT_LIMITS`.
    temporary_setpoint_until_next_switch: Mapped[int] = mapped_column(
        Integer, default=1, server_default=text("1"), nullable=False
    )
    temporary_setpoint_minutes: Mapped[int] = mapped_column(
        Integer, default=120, server_default=text("120"), nullable=False
    )
    # --- Solar setback ---------------------------------------------------------
    # Off by default, and effectively off regardless of this flag while latitude or
    # longitude is unset (there is no sensible default location -- CLAUDE.md
    # principle 1). The location is domain configuration, not a secret, which is why
    # it lives here and not in `thermoctl.config.Settings`.
    solar_forecast_enabled: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=false(), nullable=False
    )
    solar_forecast_latitude: Mapped[Decimal | None] = mapped_column(
        Numeric(6, 3), nullable=True
    )
    solar_forecast_longitude: Mapped[Decimal | None] = mapped_column(
        Numeric(6, 3), nullable=True
    )
    solar_setback_lookahead_hours: Mapped[int] = mapped_column(
        Integer, default=3, server_default=text("3"), nullable=False
    )
    default_solar_setback_max_k: Mapped[Decimal] = mapped_column(
        Numeric(3, 1), default=Decimal("2.0"), server_default=text("2.0"), nullable=False
    )
    # --- Benachrichtigungen -----------------------------------------------------
    # One on/off switch per `domain.fault_notice` notice kind, anlagenweit -- not
    # per zone, not per severity (the project owner's own words: "Einstellungen,
    # welche Benachrichtigungen wobei gesendet werden"). Default `True` for all
    # three: whoever gets notices today keeps getting them after an upgrade
    # introduces these switches, instead of silently going quiet. Gated only in
    # front of the generic delivery path (log + webhook,
    # `integrations/notification.py`) -- Home Assistant has its own path for the
    # notices it already reaches and is deliberately not coupled to these, see
    # `services/publishing.py::send_fault_notice`.
    notify_sensor_faults: Mapped[bool] = mapped_column(
        Boolean, default=True, server_default=true(), nullable=False
    )
    notify_bridge_faults: Mapped[bool] = mapped_column(
        Boolean, default=True, server_default=true(), nullable=False
    )
    notify_command_failures: Mapped[bool] = mapped_column(
        Boolean, default=True, server_default=true(), nullable=False
    )
    # A fourth, deliberately separate kind (not folded into `notify_sensor_faults`):
    # a stuck reading is not a sensor failure -- the zone keeps regulating on it
    # (`services/ingest.py::advance_zone_state`, `sensor_stuck`) instead of falling
    # back to frost protection -- and muting one must not silence the other.
    notify_stuck_sensor: Mapped[bool] = mapped_column(
        Boolean, default=True, server_default=true(), nullable=False
    )
    # A fifth kind, again its own: a forgotten open window with cold air outside
    # (`domain.window_alarm`) is neither a sensor problem nor a stuck reading, and
    # muting either of those two must not also mute this one.
    notify_window_alarm: Mapped[bool] = mapped_column(
        Boolean, default=True, server_default=true(), nullable=False
    )
    # Eine sechste Art, wieder mit eigenem Schalter: eine Problemmeldung aus einer
    # Wohnung (`domain.problem_report`). Sie kommt nicht aus einem Zustandswechsel
    # der Regelung, sondern von einem Menschen -- wer sie nicht bekommen will, soll
    # sie abstellen können, ohne dafür die fünf Störungsarten mit abzuschalten.
    notify_tenant_reports: Mapped[bool] = mapped_column(
        Boolean, default=True, server_default=true(), nullable=False
    )
    # --- Außentemperatur und Fenster-Alarm --------------------------------------
    # Same pattern as a zone's input sensors (`zone_temperature_source`) -- picked from
    # the known Zigbee2MQTT devices with a `temperature` capability -- but exactly one
    # for the whole plant, not several per zone: there is only one outside. `SET NULL`,
    # so deleting the device does not also delete this row.
    outdoor_temperature_source_device_id: Mapped[int | None] = mapped_column(
        ForeignKey("device.id", ondelete="SET NULL"), nullable=True
    )
    # How long a window may stay open before it counts, together with cold outdoor
    # air, as "forgotten" rather than "airing out". 30 minutes: a deliberate airing
    # ("Stoßlüften") is commonly recommended for five to ten minutes; thirty is
    # comfortably longer than any ordinary airing while still catching a forgotten
    # window well within the hour, not after the room has already cooled down for
    # half a day. Bounds in `domain.plant_settings.LIMITS` (5 to 240 minutes).
    window_alarm_open_minutes: Mapped[int] = mapped_column(
        Integer, default=30, server_default=text("30"), nullable=False
    )
    # Below this outdoor temperature, an open window starts pulling real heat out
    # of a room fast enough that leaving it open matters. 5°C is an outdoor-air
    # figure and is deliberately not compared against a zone's frost-protection
    # setpoint (16.0°C in `zone_setpoint`) -- that is a *room* temperature, a
    # different quantity entirely, and the two are not on the same scale. The
    # point of 5°C is to catch a forgotten window while there is still a wide
    # margin before the room itself could ever approach frost, not to mark the
    # outdoor temperature at which frost becomes likely. Bounds in
    # `domain.plant_settings.WINDOW_ALARM_LIMITS` (-20 to 15 °C).
    window_alarm_outdoor_threshold_c: Mapped[Decimal] = mapped_column(
        Numeric(4, 1), default=Decimal("5.0"), server_default=text("5.0"), nullable=False
    )
    # --- Fenster-Erkennung aus einem Temperatursturz -----------------------------
    # Anlagenweit, like the window-alarm thresholds above -- there is exactly one
    # set of thresholds, but per-zone whether they are used at all
    # (`Zone.window_temp_drop_detection_enabled`, default off). See
    # `domain.window_temperature_drop` for the full reasoning behind these five
    # values and their explicitly documented uncertainty; bounds in
    # `domain.plant_settings.WINDOW_TEMP_DROP_LIMITS`.
    window_temp_drop_window_minutes: Mapped[int] = mapped_column(
        Integer, default=15, server_default=text("15"), nullable=False
    )
    window_temp_drop_threshold_k: Mapped[Decimal] = mapped_column(
        Numeric(3, 1), default=Decimal("0.8"), server_default=text("0.8"), nullable=False
    )
    window_temp_drop_heating_off_minutes: Mapped[int] = mapped_column(
        Integer, default=60, server_default=text("60"), nullable=False
    )
    # Maximum duration of an open virtual contact, measured from detection.
    window_temp_drop_max_suspected_minutes: Mapped[int] = mapped_column(
        Integer, default=120, server_default=text("120"), nullable=False
    )
    # How long detection pauses after the maximum duration is reached.
    window_temp_drop_silence_minutes: Mapped[int] = mapped_column(
        Integer, default=60, server_default=text("60"), nullable=False
    )
    # The webhook's delivery state -- what the interface's second part shows.
    # `notify_last_attempt_at` and `notify_last_ok` are `NULL` together until the
    # first attempt ever happens (no webhook configured, or the service has never
    # tried to reach one yet); `notify_last_ok` alone tells success from failure
    # once an attempt has happened. `notify_last_error` carries a short,
    # operator-facing reason on failure -- deliberately shortened, and never the
    # webhook's token or its full address, because this column is shown back in
    # the interface (see `integrations/notification.py::deliver`).
    # Empfänger der Störungsmeldungen, in der Oberfläche gesetzt und nie zurückgegeben.
    # NULL: nie gesetzt, die Umgebung liefert den Startwert. "": gelöscht. Gelesen nur
    # über `integrations.notification.with_recipient`.
    notify_webhook: Mapped[str | None] = mapped_column(String(2048), nullable=True)
    notify_webhook_token: Mapped[str | None] = mapped_column(String(512), nullable=True)
    # Meross-Konto aus der Oberfläche; NULL/"" wie beim Empfänger oben. Gelesen nur über
    # `domain.meross_account.with_account`; das Passwort wird nie zurückgegeben.
    meross_api_base: Mapped[str | None] = mapped_column(String(2048), nullable=True)
    meross_email: Mapped[str | None] = mapped_column(String(254), nullable=True)
    meross_password: Mapped[str | None] = mapped_column(String(512), nullable=True)
    notify_last_attempt_at: Mapped[datetime | None] = mapped_column(
        DateTime, nullable=True
    )
    notify_last_ok: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    notify_last_error: Mapped[str | None] = mapped_column(String(255), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, onupdate=utcnow, nullable=False
    )


class ClusterClaim(Base):
    """Exactly one row: who currently leads the Aktiv-Bereitschafts-Verbund.

    Two instances share this database and the same MQTT broker; at most one of
    them may run the control cycle and switch actuators at any moment. This row
    is the single fact both sides check and update, and the transfer of
    leadership is a single atomic ``UPDATE`` against it -- see
    `services/cluster.py`, which is the only module allowed to touch it.

    ``holder_id`` and ``expires_at`` are compared and written using the
    database's own clock (``func.now()``), never a value either instance's own
    host clock computed -- two machines never agree on the time closely enough
    to arbitrate who gets to switch a heater, and the database they both already
    share is the one clock both sides can agree on without needing to.

    Seeded by the migration that introduces this table (``holder_id=""``,
    ``expires_at`` far in the past -- unclaimed, so the first instance that ever
    asks wins immediately). A schema built directly via
    ``Base.metadata.create_all()`` -- every test in this suite -- has the table
    but not the row; `services/cluster.py` treats that as "clustering was never
    engaged" and fails open to "this process leads", so the whole existing test
    suite keeps working unchanged. A real installation's schema carries the row
    from this migration onward, and from that point on it governs strictly.
    """

    __tablename__ = "cluster_claim"
    __table_args__ = (CheckConstraint("id = 1", name="genau_eine_zeile"),)

    id: Mapped[int] = mapped_column(
        Integer, primary_key=True, autoincrement=False, default=1
    )
    # The claiming instance's identity (`services/cluster.instance_id()`) --
    # empty after an explicit release, never `NULL` (comparing `NULL` with `=`
    # is never true in SQL, which would make an intentionally released claim
    # unclaimable by the very check meant to detect that).
    holder_id: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)


class AuditEvent(Base):
    """What should still be answerable weeks later.

    Written in the same transaction as the change, so that no entry exists for a
    change that did not take place.
    """

    __tablename__ = "audit_event"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    occurred_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, nullable=False, index=True
    )
    source_id: Mapped[int] = mapped_column(ForeignKey("actor_source.id"), nullable=False)
    actor_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("user.id", ondelete="SET NULL"), nullable=True
    )
    actor_token_id: Mapped[int | None] = mapped_column(
        ForeignKey("api_token.id", ondelete="SET NULL"), nullable=True
    )
    action: Mapped[str] = mapped_column(String(64), nullable=False)
    object_type: Mapped[str] = mapped_column(String(64), nullable=False)
    object_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    summary: Mapped[str] = mapped_column(String(255), nullable=False)
    detail: Mapped[str | None] = mapped_column(Text, nullable=True)
