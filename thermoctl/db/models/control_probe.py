from datetime import datetime

from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from thermoctl.db.base import Base


class ControlProbe(Base):
    """One Stellprobe aus der Ferne (Karte E5305D78): one ordinary on/off output,
    switched on for `domain.control_probe.PROBE_DURATION`, then back to control.

    The deadline lives here, on the device, so the return needs nobody outside:
    `services/publishing.py` reads this row every cycle and lets control decide again
    once `ends_at` has passed -- also after a restart, also when the maintenance
    connection that started the probe is long gone.

    `returned_at`/`returned_heating` are written by the first publication cycle after
    the deadline: what control wanted at that moment, so a switch-off at the return is
    followed by the minimum off time like any other switch-off. `switch_outcome` is
    the command-log outcome of the probe's own ON (`executed`, `failed`, `suppressed`),
    `NULL` until the publication cycle has tried it.

    No temperature, no setpoint, no device name: who and why sit in the audit log.
    """

    __tablename__ = "control_probe"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    device_id: Mapped[int | None] = mapped_column(
        ForeignKey("device.id", ondelete="SET NULL"), nullable=True, index=True
    )
    zone_id: Mapped[int | None] = mapped_column(
        ForeignKey("zone.id", ondelete="SET NULL"), nullable=True
    )
    started_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    ends_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, index=True)
    person: Mapped[str] = mapped_column(String(255), nullable=False)
    grant_id: Mapped[str] = mapped_column(String(32), nullable=False)
    switch_outcome: Mapped[str | None] = mapped_column(String(16), nullable=True)
    returned_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    returned_heating: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
