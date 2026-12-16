# ruff: noqa: E501
from datetime import datetime
from decimal import Decimal

from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    Integer,
    Numeric,
    String,
    UniqueConstraint,
    false,
)
from sqlalchemy.orm import Mapped, mapped_column

from thermoctl.db.base import Base


class Device(Base):
    """A device, as it is reachable via its binding.

    Separate from the role it plays in a zone: the same switching actuator can hang off
    Zigbee2MQTT or Meross without the zone noticing anything of it.
    """

    __tablename__ = "device"
    __table_args__ = (
        UniqueConstraint(
            "integration_id", "external_id", "is_external_zigbee",
            name="adresse_je_anbindung_und_zigbee_herkunft",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    integration_id: Mapped[int] = mapped_column(ForeignKey("integration.id"), nullable=False)
    # 191 characters: under utf8mb4 the limit of indexable key length in MariaDB
    external_id: Mapped[str] = mapped_column(String(191), nullable=False)
    # A local bridge can send a name shaped like an external address. Scope is
    # stored separately so the same address cannot inherit another device's role.
    is_external_zigbee: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=false(), nullable=False
    )
    # Zigbee only: the hardware address. `external_id` stays the current Zigbee2MQTT
    # name (the MQTT topic) and follows a rename; this column says which row it is.
    # Not unique: rows from before the column existed have none.
    ieee_address: Mapped[str | None] = mapped_column(String(64), nullable=True)
    display_name: Mapped[str] = mapped_column(String(128), nullable=False)
    model: Mapped[str | None] = mapped_column(String(128), nullable=True)
    is_enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    is_group: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=false(), nullable=False
    )
    first_seen_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class DeviceCapabilityLink(Base):
    __tablename__ = "device_capability_link"

    device_id: Mapped[int] = mapped_column(
        ForeignKey("device.id", ondelete="CASCADE"), primary_key=True
    )
    capability_id: Mapped[int] = mapped_column(ForeignKey("device_capability.id"), primary_key=True)


class ZoneDevice(Base):
    __tablename__ = "zone_device"
    __table_args__ = (
        UniqueConstraint("zone_id", "device_id", "device_role_id", name="rolle_je_zuordnung"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    zone_id: Mapped[int] = mapped_column(ForeignKey("zone.id", ondelete="CASCADE"), nullable=False)
    device_id: Mapped[int] = mapped_column(ForeignKey("device.id"), nullable=False)
    device_role_id: Mapped[int] = mapped_column(ForeignKey("device_role.id"), nullable=False)
    sort_order: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    # Nur für die Rolle Aktor und nur für ein Thermostatventil sinnvoll.
    temperature_backup_offset_k: Mapped[Decimal | None] = mapped_column(
        Numeric(4, 2), default=Decimal("0"), server_default="0", nullable=True
    )

    # Betriebsart des Ventils, Codes und Regeln in `domain/thermostat_mode.py`:
    # `controlled` (thermoctl schaltet), `self_regulating` (Soll- und Istwert werden
    # geschrieben) oder `reading_only` (nur der Istwert). Kurzer String statt ENUM.
    thermostat_mode: Mapped[str] = mapped_column(
        String(16), default="controlled", server_default="controlled", nullable=False
    )


class ZoneTemperatureSource(Base):
    """A temperature sensor whose reading feeds a zone's actual temperature.

    A zone has any number of them (none means: no measurement source). The
    order in `sort_order` is the display order. Falls away with the zone and with
    the device: a deleted sensor simply leaves the list.
    """

    __tablename__ = "zone_temperature_source"
    __table_args__ = (UniqueConstraint("zone_id", "device_id", name="fuehler_je_zone"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    zone_id: Mapped[int] = mapped_column(ForeignKey("zone.id", ondelete="CASCADE"), nullable=False)
    device_id: Mapped[int] = mapped_column(
        ForeignKey("device.id", ondelete="CASCADE"), nullable=False
    )
    sort_order: Mapped[int] = mapped_column(
        Integer, default=0, server_default="0", nullable=False
    )


class ControllerBinding(Base):
    """What a button press on a controller triggers.

    Why this lives in the database and not in the source code: how a device names its
    buttons is decided by Zigbee2MQTT per model -- one sends `single_plus`, the next
    `button_1_single`, the one after that `up_open`. A table in code would be exactly
    the kind of hard wiring this project is built against (Principle 1), and it would
    be wrong for every device not yet listed in it.

    Instead, the service remembers which actions a device has **actually** sent, and
    the interface lets them be assigned. This way every device that sends an `action`
    field at all works, without anyone reading its data sheet.
    """

    __tablename__ = "controller_binding"
    __table_args__ = (
        UniqueConstraint("device_id", "action_code", name="aktion_je_geraet"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    device_id: Mapped[int] = mapped_column(
        ForeignKey("device.id", ondelete="CASCADE"), nullable=False
    )
    # The value that Zigbee2MQTT sends in the `action` field.
    action_code: Mapped[str] = mapped_column(String(64), nullable=False)
    command_id: Mapped[int] = mapped_column(
        ForeignKey("controller_command.id"), nullable=False
    )
    # Only for commands that need a magnitude -- the step size when adjusting. Otherwise
    # None: a boost has no step size, and a 0 next to it would be a claim about
    # something that does not exist.
    #
    # One decimal place, not two: a setpoint only ever carries one after
    # `temperatur_pruefen` anyway, and a quarter-degree step size would be a promise
    # broken on the very first press.
    step_k: Mapped[Decimal | None] = mapped_column(Numeric(3, 1), nullable=True)


class DeviceProperty(Base):
    __tablename__ = "device_property"
    __table_args__ = (UniqueConstraint("device_id", "name", name="merkmal_je_geraet"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    device_id: Mapped[int] = mapped_column(ForeignKey("device.id", ondelete="CASCADE"), nullable=False)
    name: Mapped[str] = mapped_column(String(191), nullable=False)
    value_type: Mapped[str] = mapped_column(String(16), nullable=False)
    unit: Mapped[str | None] = mapped_column(String(32), nullable=True)
    min_value: Mapped[Decimal | None] = mapped_column(Numeric(12, 4), nullable=True)
    max_value: Mapped[Decimal | None] = mapped_column(Numeric(12, 4), nullable=True)
    is_readable: Mapped[bool] = mapped_column(Boolean, nullable=False)
    is_writable: Mapped[bool] = mapped_column(Boolean, nullable=False)
    last_value_text: Mapped[str | None] = mapped_column(String(191), nullable=True)
    last_value_number: Mapped[Decimal | None] = mapped_column(Numeric(12, 4), nullable=True)
    last_value_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class DevicePropertyValue(Base):
    __tablename__ = "device_property_value"
    __table_args__ = (UniqueConstraint("property_id", "value", name="wert_je_merkmal"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    property_id: Mapped[int] = mapped_column(ForeignKey("device_property.id", ondelete="CASCADE"), nullable=False)
    value: Mapped[str] = mapped_column(String(191), nullable=False)
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)


class ControllerChannel(Base):
    __tablename__ = "controller_channel"
    __table_args__ = (UniqueConstraint("device_id", "property_name", name="kanal_je_merkmal"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    device_id: Mapped[int] = mapped_column(ForeignKey("device.id", ondelete="CASCADE"), nullable=False)
    property_name: Mapped[str] = mapped_column(String(191), nullable=False)
    direction: Mapped[str] = mapped_column(String(8), nullable=False)
    kind_id: Mapped[int] = mapped_column(ForeignKey("channel_kind.id"), nullable=False)
    zone_id: Mapped[int | None] = mapped_column(ForeignKey("zone.id", ondelete="CASCADE"), nullable=True)
    source_device_id: Mapped[int | None] = mapped_column(ForeignKey("device.id", ondelete="SET NULL"), nullable=True)
    fixed_text: Mapped[str | None] = mapped_column(String(191), nullable=True)
    fixed_number: Mapped[Decimal | None] = mapped_column(Numeric(12, 4), nullable=True)
