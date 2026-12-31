"""A new room reaches the stored overviews (card 28CE5F73).

The default layout is built from the visible rooms on every read; a stored one is not. So
creating a room adds a room tile to every stored layout that has a room section. Only the new
room is added, so rooms a user removed stay away. No rights are decided here: reading the
layout filters the tiles against the current rights, as for every other tile.
"""

from sqlalchemy import select
from sqlalchemy.orm import Session

from thermoctl.db.base import utcnow
from thermoctl.db.models.dashboard import (
    MAX_TILES_PER_SECTION,
    DashboardLayout,
    DashboardSection,
    DashboardTile,
)

#: Title of the room section in the default layout. A stored section of this name that is
#: empty still counts as one (customised before the first room existed).
ROOM_SECTION_TITLE = "Deine Räume"


def _room_section(
    sections: list[DashboardSection], tiles: list[DashboardTile]
) -> DashboardSection | None:
    """The room section with space for one more tile: most room tiles first, then order."""
    best: tuple[int, DashboardSection] | None = None
    for section in sections:
        own = [tile for tile in tiles if tile.section_id == section.id]
        rooms = sum(tile.kind == "room" for tile in own)
        is_room_section = rooms > 0 or (not own and section.title == ROOM_SECTION_TITLE)
        if not is_room_section or len(own) >= MAX_TILES_PER_SECTION:
            continue
        if best is None or rooms > best[0]:
            best = (rooms, section)
    return best[1] if best else None


def add_room_tile(session: Session, zone_id: int) -> None:
    """Appends the room to each stored layout that has a room section.

    The version counts up, so that an editor opened before gets a conflict instead of
    silently saving the overview without the new room. All reads are locking reads: a
    concurrent save or room creation waits, or (MariaDB snapshot isolation) collides.
    """
    layouts = session.scalars(
        select(DashboardLayout)
        .where(DashboardLayout.customized)
        .order_by(DashboardLayout.user_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    ).all()
    for layout in layouts:
        sections = list(
            session.scalars(
                select(DashboardSection)
                .where(DashboardSection.user_id == layout.user_id)
                .order_by(DashboardSection.position)
                .with_for_update()
            )
        )
        tiles = list(
            session.scalars(
                select(DashboardTile)
                .where(DashboardTile.section_id.in_([section.id for section in sections]))
                .with_for_update()
            )
        )
        section = _room_section(sections, tiles)
        if section is None:
            continue
        position = max((t.position for t in tiles if t.section_id == section.id), default=-1)
        session.add(
            DashboardTile(
                section_id=section.id,
                position=position + 1,
                kind="room",
                zone_id=zone_id,
                title="",
                period_days=1,
                width=4,
                note="",
                show_pi=False,
            )
        )
        layout.version += 1
        layout.updated_at = utcnow()
    session.flush()
