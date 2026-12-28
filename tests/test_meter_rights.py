"""The rights `meter.read` and `meter.manage` (card 0E1BC613).

`meter.read` shows consumption and is nobody's by default: not in an example group, not
pre-selected for a token. `meter.manage` administers meters and is not a way to read them.
"""

from sqlalchemy import select
from sqlalchemy.orm import Session

from thermoctl.db.models.identity import AccessGroup, GroupPermission
from thermoctl.db.models.lookup import PERMISSIONS, Permission
from thermoctl.domain.authz import PERMISSION_AREAS
from thermoctl.domain.token_presets import PRESETS
from thermoctl.setup import create_setup_token, run_setup


def test_meter_read_is_per_room_and_meter_manage_is_plant_wide() -> None:
    scoped = {code: zone_scoped for code, _text, zone_scoped in PERMISSIONS}
    assert scoped["meter.read"] is True
    assert scoped["meter.manage"] is False


def test_both_rights_appear_on_the_group_page() -> None:
    codes = [code for _title, _detail, codes in PERMISSION_AREAS for code in codes]
    assert codes.count("meter.read") == 1
    assert codes.count("meter.manage") == 1


def test_no_token_preset_selects_meter_read() -> None:
    for name, codes in PRESETS.items():
        assert "meter.read" not in codes, name


def test_a_new_installation_gives_meter_read_to_no_group(session: Session) -> None:
    run_setup(
        session, token=create_setup_token(session), username="owner", display_name="Owner",
        password="an invented passphrase 123", timezone_name="Europe/Berlin",
    )

    groups_with = {
        code: set(
            session.scalars(
                select(AccessGroup.name)
                .join(GroupPermission, GroupPermission.access_group_id == AccessGroup.id)
                .join(Permission, Permission.id == GroupPermission.permission_id)
                .where(Permission.code == code)
            )
        )
        for code in ("meter.read", "meter.manage", "device.manage")
    }
    assert groups_with["meter.read"] == set()
    assert groups_with["meter.manage"] == {"Verwaltung"}
    assert groups_with["device.manage"] == {"Verwaltung"}


def test_setup_writes_the_administrators_rights_in_catalogue_order(session: Session) -> None:
    run_setup(
        session,
        token=create_setup_token(session),
        username="admin",
        display_name="Admin",
        password="only-invented-password",
        timezone_name="Europe/Vienna",
    )

    written = session.scalars(
        select(GroupPermission.permission_id)
        .join(AccessGroup, AccessGroup.id == GroupPermission.access_group_id)
        .where(AccessGroup.name == "Verwaltung")
        .order_by(GroupPermission.id)
    ).all()

    assert written == sorted(written)
