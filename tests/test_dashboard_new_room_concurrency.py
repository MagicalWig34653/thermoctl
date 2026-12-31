"""A new room and another writer of the same overview at once (card 28CE5F73).

Needs real transactions on separate connections, so it uses its own database like
`test_ui_api_schedule_concurrency.py` and runs against MariaDB only: SQLite serialises
writers over the file.
"""

from collections.abc import Iterator

import pytest
from sqlalchemy import Engine, func, select
from sqlalchemy.orm import Session, sessionmaker

from tests.conftest import TEST_DATABASE_URL
from tests.helpers import create_zone, operating_mode, source, user_with_permissions
from tests.test_ui_api_schedule_concurrency import race_engine  # noqa: F401 -- fixture
from thermoctl.db.models.dashboard import DashboardLayout, DashboardTile
from thermoctl.db.models.zone import Zone
from thermoctl.domain.administration import ConcurrentChange
from thermoctl.domain.authz import principal_for_user
from thermoctl.domain.principal import Principal
from thermoctl.domain.zones import create_zone as create_room
from thermoctl.web.ui_api_dashboard import LayoutIn, save_layout
from thermoctl.web.ui_api_rooms import RoomApiError

pytestmark = pytest.mark.skipif(
    TEST_DATABASE_URL.startswith("sqlite"), reason="Needs MariaDB (REPEATABLE READ)."
)


@pytest.fixture
def world(race_engine: Engine) -> Iterator[tuple[sessionmaker[Session], Principal, int, int]]:  # noqa: F811
    factory = sessionmaker(race_engine, expire_on_commit=False)
    with factory() as setup:
        source(setup, "web")
        zone = create_zone(setup, "kitchen")
        user = user_with_permissions(setup, "race", [("zone.read", None), ("zone.manage", None)])
        principal = principal_for_user(setup, user)
        mode = operating_mode(setup).id
        body = LayoutIn(
            version=0,
            sections=[{"title": "Räume", "tiles": [{"kind": "room", "zone_id": zone.id}]}],
        )
        save_layout(setup, principal, body)
        setup.commit()
    yield factory, principal, zone.id, mode


def _new(session: Session, principal: Principal, mode: int, name: str) -> int:
    return create_room(
        session, principal, name=name, display_name=name, operating_mode_id=mode, sort_order=0
    ).id


def _tile_zones(session: Session) -> list[int]:
    return list(session.scalars(select(DashboardTile.zone_id).order_by(DashboardTile.position)))


def test_two_rooms_at_once_never_break_the_overview(
    world: tuple[sessionmaker[Session], Principal, int, int],
) -> None:
    factory, principal, kitchen, mode = world
    with factory() as late, factory() as early:
        late.execute(select(DashboardLayout.version)).all()  # fixes the read view
        first = _new(early, principal, mode, "first")
        early.commit()
        try:
            second = _new(late, principal, mode, "second")
            late.commit()
            expected = [kitchen, first, second]
        except ConcurrentChange:
            expected = [kitchen, first]
    with factory() as check:
        assert _tile_zones(check) == expected
        assert check.scalar(select(func.count()).select_from(Zone)) == len(expected)


def test_a_save_overtaken_by_a_new_room_is_a_conflict(
    world: tuple[sessionmaker[Session], Principal, int, int],
) -> None:
    factory, principal, kitchen, mode = world
    with factory() as saver, factory() as creator:
        assert saver.get(DashboardLayout, principal.user_id) is not None
        new = _new(creator, principal, mode, "new")
        creator.commit()
        with pytest.raises(RoomApiError) as refused:
            save_layout(saver, principal, LayoutIn(version=1, sections=[]))
        assert refused.value.status_code == 409
    with factory() as check:
        assert _tile_zones(check) == [kitchen, new]
