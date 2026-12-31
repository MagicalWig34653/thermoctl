from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    Boolean,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from thermoctl.db.base import Base, TimestampMixin


class MeterPoint(TimestampMixin, Base):
    """A place where consumption is measured. It keeps the history; meters are replaceable."""

    __tablename__ = "meter_point"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    kind: Mapped[str] = mapped_column(String(32), nullable=False)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    # Without a room the meter belongs to the whole flat.
    zone_id: Mapped[int | None] = mapped_column(
        ForeignKey("zone.id", ondelete="SET NULL"), nullable=True
    )
    cutoff_month: Mapped[int] = mapped_column(Integer, default=12, nullable=False)
    cutoff_day: Mapped[int] = mapped_column(Integer, default=31, nullable=False)
    # "All fine" for the continuous flow: holds until an hour without consumption.
    flow_confirmed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # "Remind me tomorrow".
    flow_snoozed_until: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class Meter(Base):
    """One physical meter at a point, with the state the next reading is compared with."""

    __tablename__ = "meter"
    __table_args__ = (Index("ix_meter_source_external_id", "source", "external_id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    meter_point_id: Mapped[int] = mapped_column(
        ForeignKey("meter_point.id", ondelete="CASCADE"), nullable=False
    )
    source: Mapped[str] = mapped_column(String(16), nullable=False)
    external_id: Mapped[str] = mapped_column(String(64), nullable=False)
    installed_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    removed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    start_value: Mapped[Decimal] = mapped_column(Numeric(14, 3), nullable=False)
    end_value: Mapped[Decimal | None] = mapped_column(Numeric(14, 3), nullable=True)
    last_value: Mapped[Decimal] = mapped_column(Numeric(14, 3), nullable=False)
    last_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    held_value: Mapped[Decimal | None] = mapped_column(Numeric(14, 3), nullable=True)
    held_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # Set while the meter reports less than the last accepted value.
    reset_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class MeterReadingRow(Base):
    """The last accepted counter value of each hour."""

    __tablename__ = "meter_reading"
    __table_args__ = (
        UniqueConstraint("meter_id", "hour", name="uq_meter_reading_meter_hour"),
        Index("ix_meter_reading_hour", "hour"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    meter_id: Mapped[int] = mapped_column(
        ForeignKey("meter.id", ondelete="CASCADE"), nullable=False
    )
    hour: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    value: Mapped[Decimal] = mapped_column(Numeric(14, 3), nullable=False)
    received_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)


class MeterDay(Base):
    """Consumption of one meter point on one local day."""

    __tablename__ = "meter_day"
    __table_args__ = (
        UniqueConstraint("meter_point_id", "day", name="uq_meter_day_point_day"),
        Index("ix_meter_day_day", "day"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    meter_point_id: Mapped[int] = mapped_column(
        ForeignKey("meter_point.id", ondelete="CASCADE"), nullable=False
    )
    day: Mapped[date] = mapped_column(Date, nullable=False)
    consumption: Mapped[Decimal] = mapped_column(Numeric(14, 3), nullable=False)
    estimated: Mapped[bool] = mapped_column(Boolean, nullable=False)


class MeterMonth(Base):
    """Consumption and final counter value of one local month; kept for good."""

    __tablename__ = "meter_month"
    __table_args__ = (
        UniqueConstraint("meter_point_id", "month", name="uq_meter_month_point_month"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    meter_point_id: Mapped[int] = mapped_column(
        ForeignKey("meter_point.id", ondelete="CASCADE"), nullable=False
    )
    # The first day of the month.
    month: Mapped[date] = mapped_column(Date, nullable=False)
    consumption: Mapped[Decimal] = mapped_column(Numeric(14, 3), nullable=False)
    end_reading: Mapped[Decimal | None] = mapped_column(Numeric(14, 3), nullable=True)
    estimated: Mapped[bool] = mapped_column(Boolean, nullable=False)
    cutoff_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    cutoff_reading: Mapped[Decimal | None] = mapped_column(Numeric(14, 3), nullable=True)
