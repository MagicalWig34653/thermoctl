import pytest
from sqlalchemy.orm import Session

from tests.helpers import (
    create_zone,
    token_with_permissions,
    user_with_permissions,
)
from thermoctl.domain.authz import (
    Forbidden,
    has_permission,
    principal_for_token,
    principal_for_user,
    require,
    visible_zones,
)
from thermoctl.domain.credentials.tokens import issue_token, resolve_token


def test_an_installation_wide_permission_applies_to_every_zone(session: Session) -> None:
    bad = create_zone(session, "bad")
    kueche = create_zone(session, "kueche")
    user = user_with_permissions(session, "a", [("zone.read", None)])
    p = principal_for_user(session, user)
    assert has_permission(p, "zone.read", bad.id) is True
    assert has_permission(p, "zone.read", kueche.id) is True


def test_a_zone_scoped_permission_applies_only_there(session: Session) -> None:
    bad = create_zone(session, "bad")
    kueche = create_zone(session, "kueche")
    user = user_with_permissions(session, "b", [("zone.read", bad.id)])
    p = principal_for_user(session, user)
    assert has_permission(p, "zone.read", bad.id) is True
    assert has_permission(p, "zone.read", kueche.id) is False


def test_a_zone_scoped_permission_does_not_apply_installation_wide(session: Session) -> None:
    """Someone allowed only in the bathroom is not allowed 'everywhere'."""
    bad = create_zone(session, "bad")
    user = user_with_permissions(session, "c", [("zone.read", bad.id)])
    p = principal_for_user(session, user)
    assert has_permission(p, "zone.read", None) is False


def test_visible_zones_returns_only_permitted_zones(session: Session) -> None:
    bad = create_zone(session, "bad")
    create_zone(session, "kueche")
    user = user_with_permissions(session, "d", [("zone.read", bad.id)])
    visible = visible_zones(session, principal_for_user(session, user), "zone.read")
    assert [z.name for z in visible] == ["bad"]


def test_visible_zones_returns_all_zones_with_an_installation_wide_permission(
    session: Session,
) -> None:
    create_zone(session, "bad")
    create_zone(session, "kueche")
    user = user_with_permissions(session, "e", [("zone.read", None)])
    visible = visible_zones(session, principal_for_user(session, user), "zone.read")
    assert {z.name for z in visible} == {"bad", "kueche"}


def test_visible_zones_is_empty_without_a_permission(session: Session) -> None:
    create_zone(session, "bad")
    user = user_with_permissions(session, "f", [])
    assert visible_zones(session, principal_for_user(session, user), "zone.read") == []


def test_require_raises_without_a_permission(session: Session) -> None:
    bad = create_zone(session, "bad")
    user = user_with_permissions(session, "g", [])
    p = principal_for_user(session, user)
    with pytest.raises(Forbidden):
        require(p, "zone.read", bad.id)


def test_permissions_from_multiple_groups_are_combined(session: Session) -> None:
    bad = create_zone(session, "bad")
    kueche = create_zone(session, "kueche")
    user = user_with_permissions(
        session, "h", [("zone.read", bad.id)], second_group=[("zone.read", kueche.id)]
    )
    p = principal_for_user(session, user)
    assert has_permission(p, "zone.read", bad.id) is True
    assert has_permission(p, "zone.read", kueche.id) is True


def test_a_token_may_not_have_more_than_its_owner(session: Session) -> None:
    """If the owner loses a permission, the token loses it too when checked."""
    bad = create_zone(session, "bad")
    kueche = create_zone(session, "kueche")
    user = user_with_permissions(session, "i", [("zone.read", bad.id)])
    token = token_with_permissions(session, user, [("zone.read", bad.id),
                                                ("zone.read", kueche.id)])
    p = principal_for_token(session, token)
    assert has_permission(p, "zone.read", bad.id) is True
    assert has_permission(p, "zone.read", kueche.id) is False


def test_a_token_can_have_less_than_its_owner(session: Session) -> None:
    bad = create_zone(session, "bad")
    user = user_with_permissions(session, "j", [("zone.read", None),
                                                 ("zone.manage", None)])
    token = token_with_permissions(session, user, [("zone.read", None)])
    p = principal_for_token(session, token)
    assert has_permission(p, "zone.read", bad.id) is True
    assert has_permission(p, "zone.manage", bad.id) is False


def test_an_inactive_user_has_no_permissions(session: Session) -> None:
    bad = create_zone(session, "bad")
    user = user_with_permissions(session, "k", [("zone.read", None)])
    user.is_active = False
    session.flush()
    p = principal_for_user(session, user)
    assert has_permission(p, "zone.read", bad.id) is False


def test_a_revoked_token_has_no_permissions(session: Session) -> None:
    from thermoctl.db.base import utcnow

    bad = create_zone(session, "bad")
    user = user_with_permissions(session, "l", [("zone.read", None)])
    token = token_with_permissions(session, user, [("zone.read", None)])
    token.revoked_at = utcnow()
    session.flush()
    assert has_permission(principal_for_token(session, token), "zone.read", bad.id) is False


def test_a_token_expires_at_the_exact_boundary(session: Session, monkeypatch) -> None:
    from datetime import UTC, datetime

    boundary = datetime(2026, 9, 2, 12, tzinfo=UTC)
    monkeypatch.setattr("thermoctl.domain.authz.utcnow", lambda: boundary)
    zone = create_zone(session, "grenze")
    user = user_with_permissions(session, "grenznutzer", [("zone.read", None)])
    token = token_with_permissions(session, user, [("zone.read", None)])
    token.expires_at = boundary
    session.flush()

    assert not has_permission(principal_for_token(session, token), "zone.read", zone.id)


def test_visible_zones_ignores_grants_for_other_permission_codes(session: Session) -> None:
    readable = create_zone(session, "lesbar")
    manageable = create_zone(session, "nur-verwaltbar")
    user = user_with_permissions(
        session,
        "getrennte-rechte",
        [("zone.read", readable.id), ("zone.manage", manageable.id)],
    )

    visible = visible_zones(session, principal_for_user(session, user), "zone.read")

    assert [zone.id for zone in visible] == [readable.id]


def test_denial_message_names_even_a_zero_zone_id() -> None:
    from thermoctl.domain.principal import Principal

    with pytest.raises(Forbidden, match=r"Zone 0$"):
        require(Principal(user_id=1, token_id=None, grants=frozenset()), "zone.read", 0)


def test_every_permission_belongs_to_exactly_one_area() -> None:
    """The interface shows permissions grouped by area. A new permission belonging to
    no area would be invisible there -- it could then only be granted through the
    database, and no one would notice it was missing."""
    from thermoctl.db.models.lookup import PERMISSIONS
    from thermoctl.domain.authz import PERMISSION_AREAS

    categorized = [code for _name, _hint, codes in PERMISSION_AREAS for code in codes]
    all_permissions = [code for code, _description, _zone_scoped in PERMISSIONS]

    assert sorted(categorized) == sorted(all_permissions), (
        "Not categorized: " + ", ".join(sorted(set(all_permissions) - set(categorized)))
        + " | unknown: " + ", ".join(sorted(set(categorized) - set(all_permissions)))
    )
    assert len(categorized) == len(set(categorized)), "A permission appears in two areas"


def test_a_token_whose_owner_is_gone_carries_no_permissions(session: Session) -> None:
    """A token is never more than its owner -- and an owner who no longer exists has
    nothing to lend.

    The scope is intersected with the owner's on every request precisely so that
    losing a permission takes it away from the tokens too. A deleted account is the
    extreme case of that, and it must end in an empty set rather than in the token's
    own stored scope, which would otherwise outlive the person it belonged to.
    """
    owner = user_with_permissions(session, "verschwundener", [("zone.read", None)])
    _token, plaintext = issue_token(session, owner, "sein-token", [("zone.read", None)], None)
    session.flush()
    token = resolve_token(session, plaintext)
    assert token is not None

    session.delete(owner)
    session.flush()

    principal = principal_for_token(session, token)
    assert principal.grants == frozenset()
    assert not has_permission(principal, "zone.read", None)


# --- Mutationslücken (Karte 9DA046F3) --------------------------------------------------------


def test_the_profile_comes_only_from_the_users_own_groups(session: Session) -> None:
    from thermoctl.db.models.identity import AccessGroup
    from thermoctl.domain.ui_profile import WebUiProfile

    mieter = user_with_permissions(
        session, "mieter", [("zone.read", None)], ui_profile=WebUiProfile.TENANT
    )
    # Eine Admin-Gruppe, in der er nicht ist, und ein anderer Benutzer in einer Admin-Gruppe.
    session.add(AccessGroup(name="fremde-gruppe", ui_profile=WebUiProfile.ADMIN.value))
    user_with_permissions(session, "admin", [("zone.read", None)], ui_profile=WebUiProfile.ADMIN)
    session.flush()

    assert principal_for_user(session, mieter).ui_profile is WebUiProfile.TENANT

    admin = user_with_permissions(
        session, "admin2", [("zone.read", None)], ui_profile=WebUiProfile.ADMIN
    )
    user_with_permissions(session, "mieter2", [("zone.read", None)], ui_profile=WebUiProfile.TENANT)
    assert principal_for_user(session, admin).ui_profile is WebUiProfile.ADMIN


def test_an_inactive_user_gets_the_default_profile_not_the_group_one(session: Session) -> None:
    from thermoctl.domain.ui_profile import DEFAULT_PROFILE, WebUiProfile

    mieter = user_with_permissions(
        session, "mieter", [("zone.read", None)], ui_profile=WebUiProfile.TENANT
    )
    assert DEFAULT_PROFILE is WebUiProfile.ADMIN
    mieter.is_active = False
    session.flush()
    assert principal_for_user(session, mieter).ui_profile is DEFAULT_PROFILE


def test_zone_scope_is_plant_wide_or_a_set_of_zones() -> None:
    from dataclasses import FrozenInstanceError

    from thermoctl.domain.authz import ZoneScope

    anlage = ZoneScope(None)
    assert anlage.plant_wide is True
    assert anlage.covers(None) is True
    assert anlage.covers(7) is True

    raeume = ZoneScope(frozenset({1, 2}))
    assert raeume.plant_wide is False
    assert raeume.covers(1) is True
    assert raeume.covers(3) is False
    assert raeume.covers(None) is False
    with pytest.raises(FrozenInstanceError):
        raeume.zone_ids = None  # type: ignore[misc]


def test_permission_scope_collects_only_zones_of_that_permission(session: Session) -> None:
    from thermoctl.domain.authz import Principal, permission_scope
    from thermoctl.domain.ui_profile import DEFAULT_PROFILE

    p = Principal(
        user_id=1, token_id=None, ui_profile=DEFAULT_PROFILE,
        grants=frozenset({("a", 1), ("a", 2), ("b", 3)}),
    )
    scope = permission_scope(p, "a")
    assert scope is not None and scope.zone_ids == frozenset({1, 2})
    assert permission_scope(p, "c") is None
    wide = Principal(
        user_id=1, token_id=None, ui_profile=DEFAULT_PROFILE,
        grants=frozenset({("a", None), ("a", 1)}),
    )
    scope = permission_scope(wide, "a")
    assert scope is not None and scope.plant_wide


def test_permission_area_titles_are_spelled_with_umlauts() -> None:
    """The titles are shown to people on the consent page and in the group editor."""
    from thermoctl.domain.authz import PERMISSION_AREAS

    assert "Geräte" in [title for title, _help, _codes in PERMISSION_AREAS]
