"""Two Plus/Minus requests that overlap for real, on a stored frost zero (card D97A8012)."""

import threading
from decimal import Decimal

import pytest
from sqlalchemy import Engine, delete, select
from sqlalchemy.orm import Session

from tests.helpers import create_settings, create_zone, source, user_with_permissions
from thermoctl.db.base import Base
from thermoctl.db.models.lookup import ActorSource
from thermoctl.db.models.operations import Setting
from thermoctl.db.models.zone import ZoneSetpoint
from thermoctl.domain.principal import Principal
from thermoctl.web import ui_api_rooms


@pytest.mark.parametrize(
    ("directions", "expected"),
    [(("up", "up"), "17.0"), (("down", "down"), "15.0"), (("up", "down"), "16.0")],
)
def test_two_overlapping_steps_from_a_stored_zero_both_count(
    engine: Engine,
    monkeypatch: pytest.MonkeyPatch,
    directions: tuple[str, str],
    expected: str,
) -> None:
    with Session(engine) as setup:
        create_settings(setup)
        source(setup, "web")
        zone = create_zone(setup, "stepraceraum")
        frost = setup.get(Setting, 1).frost_protection_mode_id  # type: ignore[union-attr]
        setup.add(
            ZoneSetpoint(zone_id=zone.id, setpoint_mode_id=frost, temperature_c=Decimal("0"))
        )
        user = user_with_permissions(setup, "steprace", [("setpoint.write", None)])
        setup.commit()
        zone_id = zone.id
        principal = Principal(
            user_id=user.id,
            token_id=None,
            grants=frozenset({("zone.read", None), ("setpoint.write", None)}),
        )

    # Both requests have read the shown 16,0 before either of them writes.
    both_read = threading.Barrier(2)
    original = ui_api_rooms.resolved_setpoint
    waited = threading.local()

    def read_then_wait(*args: object, **kwargs: object) -> object:
        shown = original(*args, **kwargs)  # type: ignore[arg-type]
        if not getattr(waited, "done", False):
            waited.done = True
            both_read.wait(timeout=20)
        return shown

    monkeypatch.setattr(ui_api_rooms, "resolved_setpoint", read_then_wait)
    failures: list[BaseException] = []

    def press(direction: str) -> None:
        try:
            with Session(engine) as session:
                ui_api_rooms.step_room_setpoint(
                    zone_id,
                    ui_api_rooms.StepIn(mode_id=frost, direction=direction),
                    principal,
                    session,
                )
                session.commit()
        except BaseException as exc:  # noqa: BLE001 - reported to the main thread
            failures.append(exc)

    try:
        workers = [threading.Thread(target=press, args=(d,)) for d in directions]
        for worker in workers:
            worker.start()
        for worker in workers:
            worker.join(timeout=60)
        assert failures == []
        with Session(engine) as check:
            stored = check.scalar(
                select(ZoneSetpoint.temperature_c).where(ZoneSetpoint.zone_id == zone_id)
            )
        assert stored == Decimal(expected)
    finally:
        # Committed for real; remove it again. The audit sources stay: the session-wide
        # `engine` fixture seeds them once and later tests rely on them.
        with Session(engine) as cleanup:
            for table in reversed(Base.metadata.sorted_tables):
                if table is not ActorSource.__table__:
                    cleanup.execute(delete(table))
            cleanup.commit()
