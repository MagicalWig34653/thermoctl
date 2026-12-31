"""The rules behind user, group, and permission management.

Two of them decide whether a running installation stays operable: you cannot
lock yourself out, and an installation-wide permission cannot be restricted
to a zone where it would never apply.
"""

import pytest
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from tests.helpers import (
    create_passkey,
    create_user,
    create_zone,
    ensure_permission,
    source,
    token_with_permissions,
    user_with_permissions,
)
from thermoctl.db.models.identity import AccessGroup, GroupPermission, User, UserAccessGroup
from thermoctl.db.models.lookup import Permission
from thermoctl.db.models.operations import AuditEvent
from thermoctl.db.models.passkey import UserPasskey
from thermoctl.domain.administration import (
    AdministrationError,
    ConcurrentChange,
    create_group,
    delete_group,
    grant_permission,
    revoke_permission,
    serialized_change,
    set_group_permissions,
    set_group_ui_profile,
    set_password,
    set_user_active,
    set_user_group,
)
from thermoctl.domain.administration import (
    create_user as domain_create_user,
)
from thermoctl.domain.credentials.sessions import create_session


@pytest.fixture(autouse=True)
def _source(session: Session) -> None:
    source(session, "web")


def test_creating_a_user_writes_an_audit_entry_and_a_group_assignment(session: Session) -> None:
    group = create_group(
        session, name="Bedienung", description=None, actor_id=None
    )
    user = domain_create_user(
        session, username="neu", display_name="Neu", password="passwort-lang-genug",
        group_ids=[group.id], actor_id=None,
    )
    assignment = session.scalar(
        select(UserAccessGroup).where(UserAccessGroup.user_id == user.id)
    )
    assert assignment is not None and assignment.access_group_id == group.id
    assert session.scalar(
        select(AuditEvent).where(AuditEvent.action == "user.created")
    ) is not None


def test_a_duplicate_username_is_rejected(session: Session) -> None:
    domain_create_user(
        session, username="doppelt", display_name="Erst", password="passwort-lang-genug",
        group_ids=[], actor_id=None,
    )
    with pytest.raises(AdministrationError, match="gibt es bereits"):
        domain_create_user(
            session, username="doppelt", display_name="Zweit",
            password="passwort-lang-genug", group_ids=[], actor_id=None,
        )


def test_a_too_short_password_leaves_no_half_created_user(session: Session) -> None:
    """Exactly the bug that was in the setup form: the exception only came
    after the write had already happened."""
    from thermoctl.db.models.identity import User
    from thermoctl.domain.credentials.passwords import PasswordTooShort

    with pytest.raises(PasswordTooShort):
        domain_create_user(
            session, username="zukurz", display_name="Zu kurz", password="kurz",
            group_ids=[], actor_id=None,
        )
    assert session.scalar(select(User).where(User.username == "zukurz")) is None


def test_the_last_administrator_cannot_be_deactivated(session: Session) -> None:
    """Without this rule, a single mistake is enough to make a running
    heating control unusable — with access left only through the database."""
    administrator = user_with_permissions(session, "einziger", [("user.manage", None)])
    with pytest.raises(AdministrationError, match="letzte aktive Benutzer"):
        set_user_active(session, administrator, False, actor_id=None)
    assert administrator.is_active is True


def test_the_second_to_last_administrator_can_be_deactivated(session: Session) -> None:
    """The lock must only catch the truly last one — otherwise it would get in the way."""
    first = user_with_permissions(session, "erster", [("user.manage", None)])
    user_with_permissions(session, "zweiter", [("user.manage", None)])
    set_user_active(session, first, False, actor_id=None)
    assert first.is_active is False


def test_an_already_deactivated_second_administrator_does_not_count(session: Session) -> None:
    """A deactivated administrator cannot reactivate anyone — they do not count."""
    active = user_with_permissions(session, "aktiv", [("user.manage", None)])
    inactive = user_with_permissions(session, "inaktiv", [("user.manage", None)])
    inactive.is_active = False
    session.flush()
    with pytest.raises(AdministrationError):
        set_user_active(session, active, False, actor_id=None)


def test_a_deactivated_user_can_be_reactivated(session: Session) -> None:
    user = create_user(session, "wieder-da")
    set_user_active(session, user, False, actor_id=None)
    set_user_active(session, user, True, actor_id=None)
    assert user.is_active is True


def test_an_installation_wide_permission_cannot_be_restricted_to_a_zone(
    session: Session,
) -> None:
    """The model has held this guarantee since subproject 1 — here it gets redeemed.

    `hat_recht()` always checks a non-zone-scoped permission without a zone.
    Granted with a zone, it would sit in the permission list and never apply.
    A grant that looks like it worked is worse than one that was rejected.
    """
    ensure_permission(session, "user.manage", zone_scoped=False)
    zone = create_zone(session, "bad")
    group = create_group(session, name="Falsch", description=None, actor_id=None)
    with pytest.raises(AdministrationError, match="ganze Anlage"):
        grant_permission(session, group, "user.manage", zone.id, actor_id=None)


def test_a_zone_scoped_permission_may_carry_a_zone(session: Session) -> None:
    ensure_permission(session, "zone.read", zone_scoped=True)
    zone = create_zone(session, "küche")
    group = create_group(session, name="Küchenleser", description=None, actor_id=None)
    entry = grant_permission(session, group, "zone.read", zone.id, actor_id=None)
    assert entry.zone_id == zone.id


def test_granting_a_permission_twice_yields_one_row(session: Session) -> None:
    ensure_permission(session, "zone.read", zone_scoped=True)
    group = create_group(session, name="Doppelt", description=None, actor_id=None)
    first = grant_permission(session, group, "zone.read", None, actor_id=None)
    second = grant_permission(session, group, "zone.read", None, actor_id=None)
    assert first.id == second.id


def test_an_unknown_permission_is_rejected(session: Session) -> None:
    group = create_group(session, name="Leer", description=None, actor_id=None)
    with pytest.raises(AdministrationError, match="gibt es nicht"):
        grant_permission(session, group, "gibt.es.nicht", None, actor_id=None)


def test_a_builtin_group_cannot_be_deleted(session: Session) -> None:
    group = AccessGroup(name="Verwaltung", is_builtin=True)
    session.add(group)
    session.flush()
    with pytest.raises(AdministrationError, match="eingebaute Gruppe"):
        delete_group(session, group, actor_id=None)


def test_the_last_source_of_the_management_permission_cannot_be_removed(
    session: Session,
) -> None:
    """Neither by deleting the group nor by revoking the permission."""
    user_with_permissions(session, "verwalter", [("user.manage", None)])
    group = session.scalar(
        select(AccessGroup).where(AccessGroup.name == "gruppe-verwalter")
    )
    assert group is not None
    with pytest.raises(AdministrationError, match="einzige verbliebene"):
        delete_group(session, group, actor_id=None)

    permission_id = session.scalar(select(Permission.id).where(Permission.code == "user.manage"))
    entry = session.scalar(
        select(GroupPermission).where(
            GroupPermission.access_group_id == group.id,
            GroupPermission.permission_id == permission_id,
        )
    )
    assert entry is not None
    with pytest.raises(AdministrationError, match="einzige verbliebene"):
        revoke_permission(session, entry, actor_id=None)


def test_a_group_without_the_management_permission_can_be_deleted(session: Session) -> None:
    user_with_permissions(session, "chef", [("user.manage", None)])
    dispensable = create_group(
        session, name="Entbehrlich", description=None, actor_id=None
    )
    delete_group(session, dispensable, actor_id=None)
    assert session.get(AccessGroup, dispensable.id) is None


def test_an_admin_group_can_be_deleted_when_no_administrator_exists_at_all(
    session: Session,
) -> None:
    """Die Sperre schützt den letzten Administrator; ohne einen gibt es nichts zu schützen."""
    from tests.helpers import ensure_permission

    ensure_permission(session, "user.manage", zone_scoped=False)
    group = create_group(session, name="Leere Verwaltung", description=None, actor_id=None)
    set_group_permissions(session, group, {("user.manage", None)}, actor_id=None)
    delete_group(session, group, actor_id=None)
    assert session.get(AccessGroup, group.id) is None


def test_setting_a_password_changes_the_hash_and_logs_it(session: Session) -> None:
    from thermoctl.domain.credentials.passwords import verify_password

    user = create_user(session, "wechsler")
    set_password(session, user, "ein-neues-langes-passwort", actor_id=None)
    assert verify_password("ein-neues-langes-passwort", user.password_hash)
    entry = session.scalar(
        select(AuditEvent).where(AuditEvent.action == "user.password_changed")
    )
    assert entry is not None
    assert "ein-neues-langes-passwort" not in (entry.summary + (entry.detail or "")), (
        "A password must never end up in the audit log."
    )


def test_an_empty_group_name_is_rejected(session: Session) -> None:
    with pytest.raises(AdministrationError, match="nicht leer"):
        create_group(session, name="   ", description=None, actor_id=None)


def test_an_empty_username_is_rejected(session: Session) -> None:
    with pytest.raises(AdministrationError, match="nicht leer"):
        domain_create_user(
            session, username="  ", display_name="X", password="passwort-lang-genug",
            group_ids=[], actor_id=None,
        )


def test_revoking_twice_does_not_change_the_timestamp(session: Session) -> None:
    """A second click must not push the revocation timestamp later — it is
    the answer to 'since when is this token no longer valid?'."""
    from thermoctl.domain.administration import revoke_token

    user = create_user(session, "tokenbesitzer")
    token = token_with_permissions(session, user, [])
    revoke_token(session, token, actor_id=None)
    first = token.revoked_at
    revoke_token(session, token, actor_id=None)
    assert token.revoked_at == first


def test_changing_a_users_group_changes_their_rights(session: Session) -> None:
    """This is the reported gap itself: the group of an existing user can change,
    and the change actually takes effect, not just the row in `user_access_group`."""
    from thermoctl.domain.authz import has_permission, principal_for_user

    user = user_with_permissions(session, "umgehängt", [("zone.read", None)])
    old_group = session.scalar(select(AccessGroup).where(AccessGroup.name == "gruppe-umgehängt"))
    assert old_group is not None
    new_group = _group_with_permissions_helper(session, "ziel", [("token.self", None)])

    set_user_group(session, user, new_group.id, actor_id=None)

    assert has_permission(principal_for_user(session, user), "token.self") is True
    assert has_permission(principal_for_user(session, user), "zone.read") is False
    membership = list(
        session.scalars(select(UserAccessGroup).where(UserAccessGroup.user_id == user.id))
    )
    assert [m.access_group_id for m in membership] == [new_group.id]


def test_assigning_no_group_removes_all_rights(session: Session) -> None:
    from thermoctl.domain.authz import has_permission, principal_for_user

    user = user_with_permissions(session, "entrechtet", [("zone.read", None)])
    set_user_group(session, user, None, actor_id=None)
    assert has_permission(principal_for_user(session, user), "zone.read") is False
    assert (
        session.scalar(select(UserAccessGroup).where(UserAccessGroup.user_id == user.id))
        is None
    )


def test_changing_a_users_group_writes_an_audit_entry_with_before_and_after(
    session: Session,
) -> None:
    user = user_with_permissions(session, "protokolliert", [("zone.read", None)])
    new_group = _group_with_permissions_helper(session, "neuegruppe", [])
    set_user_group(session, user, new_group.id, actor_id=None)
    entry = session.scalar(
        select(AuditEvent).where(AuditEvent.action == "user.group_changed")
    )
    assert entry is not None
    assert "gruppe-protokolliert" in entry.summary
    assert "neuegruppe" in entry.summary


def test_the_last_administrator_cannot_be_moved_out_of_the_management_group(
    session: Session,
) -> None:
    administrator = user_with_permissions(session, "einzigerverwalter", [("user.manage", None)])
    harmless = _group_with_permissions_helper(session, "harmlos", [("zone.read", None)])
    with pytest.raises(AdministrationError, match="letzte aktive Benutzer"):
        set_user_group(session, administrator, harmless.id, actor_id=None)
    membership = session.scalar(
        select(UserAccessGroup).where(UserAccessGroup.user_id == administrator.id)
    )
    assert membership is not None and membership.access_group_id != harmless.id


def test_the_last_administrator_cannot_be_moved_to_no_group(session: Session) -> None:
    """"Ohne Gruppe" is the other way to take `user.manage` away from the last
    active administrator, not just moving them into some other group."""
    administrator = user_with_permissions(session, "einzigohnegruppe", [("user.manage", None)])
    with pytest.raises(AdministrationError, match="letzte aktive Benutzer"):
        set_user_group(session, administrator, None, actor_id=None)
    assert (
        session.scalar(
            select(UserAccessGroup).where(UserAccessGroup.user_id == administrator.id)
        )
        is not None
    )


def test_the_second_to_last_administrator_can_change_group(session: Session) -> None:
    """The lock must only catch the truly last one -- otherwise it gets in the way."""
    first = user_with_permissions(session, "verwaltera", [("user.manage", None)])
    user_with_permissions(session, "verwalterb", [("user.manage", None)])
    harmless = _group_with_permissions_helper(session, "harmlos2", [("zone.read", None)])
    set_user_group(session, first, harmless.id, actor_id=None)
    membership = session.scalar(
        select(UserAccessGroup).where(UserAccessGroup.user_id == first.id)
    )
    assert membership is not None and membership.access_group_id == harmless.id


def test_the_last_administrator_can_move_to_another_management_group(
    session: Session,
) -> None:
    """The guard protects the permission, not the identity of the old group."""
    administrator = user_with_permissions(session, "wechseladmin", [("user.manage", None)])
    replacement = _group_with_permissions_helper(
        session, "andereverwaltung", [("user.manage", None)]
    )

    set_user_group(session, administrator, replacement.id, actor_id=None)

    membership = session.scalar(
        select(UserAccessGroup).where(UserAccessGroup.user_id == administrator.id)
    )
    assert membership is not None and membership.access_group_id == replacement.id


def test_reassigning_the_same_group_is_a_no_op(session: Session) -> None:
    """Resubmitting the group a user already has must not write a spurious audit
    entry and must not trip the lockout guard either."""
    administrator = user_with_permissions(session, "unverändert", [("user.manage", None)])
    current_group = session.scalar(
        select(AccessGroup).where(AccessGroup.name == "gruppe-unverändert")
    )
    assert current_group is not None
    set_user_group(session, administrator, current_group.id, actor_id=None)
    assert (
        session.scalar(select(AuditEvent).where(AuditEvent.action == "user.group_changed"))
        is None
    )


def test_an_unknown_group_id_is_rejected(session: Session) -> None:
    user = create_user(session, "fürsonstwas")
    with pytest.raises(AdministrationError, match="gibt es nicht"):
        set_user_group(session, user, 999999, actor_id=None)


def test_activation_audit_names_the_actual_new_state(session: Session) -> None:
    """The audit trail must not claim the opposite account state."""
    user = create_user(session, "audit-state")
    set_user_active(session, user, False, actor_id=None)
    set_user_active(session, user, True, actor_id=None)

    events = list(
        session.scalars(
            select(AuditEvent)
            .where(AuditEvent.object_id == str(user.id))
            .order_by(AuditEvent.id)
        )
    )
    assert [(event.action, event.summary) for event in events[-2:]] == [
        ("user.deactivated", "Benutzer 'audit-state' deaktiviert"),
        ("user.activated", "Benutzer 'audit-state' aktiviert"),
    ]


def test_zone_grants_are_distinct_and_the_audit_names_the_zone(session: Session) -> None:
    """A grant for one room must neither mask nor misdescribe a grant for another."""
    ensure_permission(session, "zone.read", zone_scoped=True)
    first_zone = create_zone(session, "grant-first")
    second_zone = create_zone(session, "grant-second")
    group = create_group(session, name="zone-grants", description=None, actor_id=None)

    first = grant_permission(session, group, "zone.read", first_zone.id, actor_id=None)
    second = grant_permission(session, group, "zone.read", second_zone.id, actor_id=None)

    assert first.id != second.id
    event = session.scalar(
        select(AuditEvent)
        .where(AuditEvent.action == "group.permission_granted")
        .order_by(AuditEvent.id.desc())
    )
    assert event is not None
    assert event.detail == f"eingeschränkt auf Zone {second_zone.id}"


def test_revoking_a_non_admin_permission_from_the_only_admin_group_is_allowed(
    session: Session,
) -> None:
    """The lockout guard applies only when the administration grant itself is removed."""
    user_with_permissions(
        session, "multi-right-admin", [("user.manage", None), ("zone.read", None)]
    )
    group = session.scalar(
        select(AccessGroup).where(AccessGroup.name == "gruppe-multi-right-admin")
    )
    permission = session.scalar(select(Permission).where(Permission.code == "zone.read"))
    assert group is not None and permission is not None
    entry = session.scalar(
        select(GroupPermission).where(
            GroupPermission.access_group_id == group.id,
            GroupPermission.permission_id == permission.id,
        )
    )
    assert entry is not None

    revoke_permission(session, entry, actor_id=None)

    assert session.get(GroupPermission, entry.id) is None


def test_an_admin_group_can_be_deleted_when_another_admin_source_remains(
    session: Session,
) -> None:
    """The lockout guard must not prevent safe administrative cleanup."""
    user_with_permissions(session, "admin-source-one", [("user.manage", None)])
    user_with_permissions(session, "admin-source-two", [("user.manage", None)])
    first_group = session.scalar(
        select(AccessGroup).where(AccessGroup.name == "gruppe-admin-source-one")
    )
    assert first_group is not None

    delete_group(session, first_group, actor_id=None)

    assert session.get(AccessGroup, first_group.id) is None


def test_setting_group_permissions_reports_and_applies_the_exact_difference(
    session: Session,
) -> None:
    """Bulk editing grants and revokes each requested row exactly once."""
    ensure_permission(session, "zone.read", zone_scoped=True)
    ensure_permission(session, "device.read", zone_scoped=False)
    zone = create_zone(session, "permission-difference")
    group = create_group(session, name="permission-difference", description=None, actor_id=None)
    grant_permission(session, group, "device.read", None, actor_id=None)

    changed = set_group_permissions(
        session,
        group,
        {("zone.read", zone.id)},
        actor_id=None,
    )

    assert changed == (1, 1)
    rows = list(
        session.execute(
            select(Permission.code, GroupPermission.zone_id)
            .join(GroupPermission, GroupPermission.permission_id == Permission.id)
            .where(GroupPermission.access_group_id == group.id)
        )
    )
    assert rows == [("zone.read", zone.id)]


def _group_with_permissions_helper(
    session: Session, name: str, permissions: list[tuple[str, int | None]]
) -> AccessGroup:
    """Local wrapper so this file does not need to import the private helper
    `tests.helpers._group_with_permissions` under its underscored name."""
    group = create_group(session, name=name, description=None, actor_id=None)
    for code, zone_id in permissions:
        ensure_permission(session, code, zone_scoped=zone_id is not None)
        grant_permission(session, group, code, zone_id, actor_id=None)
    return group


def test_the_last_holder_of_group_management_cannot_lose_it(session: Session) -> None:
    """`group.manage` ist wie `user.manage` geschützt: ohne Inhaber wird nichts mehr vergeben."""


    holder = user_with_permissions(session, "gruppenverwalter", [("group.manage", None)])
    with pytest.raises(AdministrationError, match="group.manage"):
        set_user_active(session, holder, False, actor_id=None)
    other = AccessGroup(name="ohne-recht")
    session.add(other)
    session.flush()
    with pytest.raises(AdministrationError, match="group.manage"):
        set_user_group(session, holder, other.id, actor_id=None)
    with pytest.raises(AdministrationError, match="group.manage"):
        set_user_group(session, holder, None, actor_id=None)
    assert holder.is_active is True


def test_group_management_permission_keeps_its_last_source(session: Session) -> None:



    holder = user_with_permissions(session, "inhaber", [("group.manage", None)])
    group = session.scalar(
        select(AccessGroup).join(UserAccessGroup).where(UserAccessGroup.user_id == holder.id)
    )
    assert group is not None
    entry = session.scalar(
        select(GroupPermission).join(Permission).where(
            GroupPermission.access_group_id == group.id, Permission.code == "group.manage"
        )
    )
    assert entry is not None
    with pytest.raises(AdministrationError, match="group.manage"):
        revoke_permission(session, entry, actor_id=None)
    with pytest.raises(AdministrationError, match="group.manage"):
        delete_group(session, group, actor_id=None)
    second = user_with_permissions(session, "zweiter", [("group.manage", None)])
    assert second.is_active
    set_user_active(session, holder, False, actor_id=None)
    assert holder.is_active is False


def test_holder_of_both_guarded_rights_cannot_drop_either_via_group(session: Session) -> None:
    """Hält jemand als Einziger beide Rechte, darf die Zielgruppe keines davon verlieren."""
    only = user_with_permissions(
        session, "beides", [("user.manage", None), ("group.manage", None)]
    )
    target = AccessGroup(name="nur-user-manage")
    session.add(target)
    session.flush()
    permission = session.scalar(select(Permission).where(Permission.code == "user.manage"))
    assert permission is not None
    session.add(GroupPermission(access_group_id=target.id, permission_id=permission.id))
    session.flush()
    with pytest.raises(AdministrationError, match="group.manage"):
        set_user_group(session, only, target.id, actor_id=None)


def test_holder_of_both_cannot_leave_for_a_group_with_neither(session: Session) -> None:
    only = user_with_permissions(
        session, "beides-2", [("user.manage", None), ("group.manage", None)]
    )
    target = AccessGroup(name="ohne-beides")
    session.add(target)
    session.flush()
    with pytest.raises(AdministrationError, match="user.manage"):
        set_user_group(session, only, target.id, actor_id=None)


# -- Zwei gleichzeitige Änderungen (Codex-Befund 4): die Sperre muss vor jeder schützenden
# Änderung genommen werden. Das Rennen selbst zeigt `tests/test_administration_race.py` unter
# MariaDB; hier steht, dass keine Stelle die Sperre vergisst (unter SQLite sichtbar).


@pytest.fixture
def lock_calls(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    import thermoctl.domain.administration as administration

    calls: list[str] = []
    original = administration.lock_guarded_permissions

    def record(session: Session) -> None:
        calls.append("lock")
        original(session)

    monkeypatch.setattr(administration, "lock_guarded_permissions", record)
    return calls


def test_which_database_errors_count_as_a_collision() -> None:
    from sqlalchemy.exc import IntegrityError, OperationalError

    import thermoctl.domain.administration as administration

    def is_collision(error: Exception) -> bool:
        return administration.is_collision(OperationalError("SELECT", {}, error))

    for code in (1020, 1062, 1205, 1213, 1451, 1452):
        assert is_collision(Exception(code, "x")), code
    assert is_collision(Exception(1305, "SAVEPOINT sa_savepoint_1 does not exist"))
    # The same number for a missing function is a programming error; so is any other code.
    assert not is_collision(Exception(1305, "FUNCTION db.f does not exist"))
    assert not is_collision(Exception(1305))
    assert not is_collision(Exception(1146, "Table doesn't exist"))
    # SQLite names its error by text: another connection committed between our read and write.
    assert is_collision(Exception("database is locked"))
    assert is_collision(Exception("database table is locked"))
    assert not is_collision(Exception("UNIQUE constraint failed: user.username"))
    # A driver error that carries no number at all is no collision either.
    assert not is_collision(Exception())
    assert not administration.is_collision(IntegrityError("INSERT", {}, Exception("kaputt")))


def test_a_collision_at_the_commit_itself_is_a_concurrent_change(
    session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The error may come only at the commit (a deadlock victim, a refused overwrite): still
    `ConcurrentChange`, the transaction rolled back -- not what the database raised."""
    from sqlalchemy.exc import OperationalError

    import thermoctl.domain.administration as administration

    rolled_back: list[bool] = []

    def commit() -> None:
        raise OperationalError("COMMIT", {}, Exception(1213, "Deadlock found"))

    monkeypatch.setattr(session, "commit", commit)
    monkeypatch.setattr(session, "rollback", lambda: rolled_back.append(True))

    with pytest.raises(ConcurrentChange):
        with administration.serialized_change(session):
            pass

    assert rolled_back == [True]


def _two_admins(session: Session) -> tuple[User, User]:
    first = user_with_permissions(session, "sperre-a", [("user.manage", None)])
    second = user_with_permissions(session, "sperre-b", [("user.manage", None)])
    return first, second


def test_deactivating_takes_the_lock_but_activating_does_not(
    session: Session, lock_calls: list[str]
) -> None:
    first, second = _two_admins(session)

    set_user_active(session, second, False, actor_id=first.id)
    assert lock_calls == ["lock"]

    lock_calls.clear()
    set_user_active(session, second, True, actor_id=first.id)
    assert lock_calls == []


def test_regrouping_takes_the_lock(session: Session, lock_calls: list[str]) -> None:
    first, second = _two_admins(session)

    set_user_group(session, second, None, actor_id=first.id)

    assert lock_calls == ["lock"]


def test_deleting_a_group_takes_the_lock(session: Session, lock_calls: list[str]) -> None:
    first, second = _two_admins(session)
    group = session.scalar(
        select(AccessGroup)
        .join(UserAccessGroup, UserAccessGroup.access_group_id == AccessGroup.id)
        .where(UserAccessGroup.user_id == second.id)
    )
    assert group is not None

    delete_group(session, group, actor_id=first.id)

    assert lock_calls == ["lock"]


def test_revoking_takes_the_lock_only_for_a_guarded_plant_wide_permission(
    session: Session, lock_calls: list[str]
) -> None:
    first, second = _two_admins(session)
    group = session.scalar(
        select(AccessGroup)
        .join(UserAccessGroup, UserAccessGroup.access_group_id == AccessGroup.id)
        .where(UserAccessGroup.user_id == second.id)
    )
    assert group is not None
    zone = create_zone(session, "sperrezone")
    ensure_permission(session, "zone.read", zone_scoped=True)
    zone_entry = grant_permission(session, group, "zone.read", zone.id, actor_id=None)
    guarded = session.scalar(
        select(GroupPermission)
        .join(Permission, Permission.id == GroupPermission.permission_id)
        .where(GroupPermission.access_group_id == group.id, Permission.code == "user.manage")
    )
    assert guarded is not None

    revoke_permission(session, zone_entry, actor_id=first.id)
    assert lock_calls == []

    revoke_permission(session, guarded, actor_id=first.id)
    assert lock_calls == ["lock"]


def test_setting_a_groups_permissions_takes_the_lock_before_it_writes(
    session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Vor dem ersten Schreiben: sonst könnte eine Transaktion, die schon Zeilen angelegt hat,
    auf die Sperre warten, während die haltende auf genau diese Zeilen wartet."""
    import thermoctl.domain.administration as administration

    first, second = _two_admins(session)
    group = session.scalar(
        select(AccessGroup)
        .join(UserAccessGroup, UserAccessGroup.access_group_id == AccessGroup.id)
        .where(UserAccessGroup.user_id == second.id)
    )
    assert group is not None
    ensure_permission(session, "zone.read", zone_scoped=False)
    events: list[str] = []
    original_lock = administration.lock_guarded_permissions
    original_grant = administration.grant_permission

    def lock(session_: Session) -> None:
        events.append("lock")
        original_lock(session_)

    def grant(*args: object, **kwargs: object) -> GroupPermission:
        events.append("grant")
        return original_grant(*args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(administration, "lock_guarded_permissions", lock)
    monkeypatch.setattr(administration, "grant_permission", grant)

    set_group_permissions(
        session, group, {("user.manage", None), ("zone.read", None)}, actor_id=first.id
    )

    assert events[0] == "lock"
    assert "grant" in events


def test_a_collision_rolls_the_change_back_completely(session: Session) -> None:
    """`serialized_change` lässt nichts Halbes zurück: was die Änderung schon vorgemerkt hat,
    wird nicht doch noch mit der nächsten Abfrage (Autoflush) geschrieben."""
    from sqlalchemy.exc import OperationalError

    from thermoctl.domain.administration import ConcurrentChange, serialized_change

    session.commit()
    with pytest.raises(ConcurrentChange):
        with serialized_change(session):
            session.add(AccessGroup(name="halb-fertig"))
            raise OperationalError("UPDATE", {}, Exception(1020, "Konflikt"))

    assert session.scalar(select(AccessGroup).where(AccessGroup.name == "halb-fertig")) is None
    assert not session.new


def test_a_change_without_a_collision_is_committed(session: Session) -> None:
    from thermoctl.domain.administration import serialized_change

    with serialized_change(session):
        session.add(AccessGroup(name="fertig"))
    session.expire_all()

    assert session.scalar(select(AccessGroup).where(AccessGroup.name == "fertig")) is not None


# --- Mutationslücken (Karte 9DA046F3): was die Läufe vom 2026-12-11 überleben ließen ---------


def test_a_single_argument_sqlite_error_is_read_by_its_text() -> None:
    """Ein SQLite-Fehler hat genau ein Argument; das erste ist der Text."""
    from sqlalchemy.exc import OperationalError

    import thermoctl.domain.administration as administration

    assert administration.is_collision(OperationalError("S", {}, Exception("database is locked")))
    assert not administration.is_collision(OperationalError("S", {}, Exception("disk I/O error")))


def test_a_collision_is_logged_with_the_database_error_cut_to_200_characters(
    caplog: pytest.LogCaptureFixture,
) -> None:
    from sqlalchemy.exc import OperationalError

    import thermoctl.domain.administration as administration

    exc = OperationalError("S", {}, Exception("x" * 300))
    with caplog.at_level("WARNING"):
        administration._collision(exc)
    assert caplog.records[-1].fehler == str(exc.orig)[:200]
    assert len(caplog.records[-1].fehler) == 200

    ohne_orig = OperationalError("S", {}, Exception("y"))
    ohne_orig.orig = None  # type: ignore[assignment]
    ohne_orig.args = ("z" * 300,)
    with caplog.at_level("WARNING"):
        administration._collision(ohne_orig)
    assert caplog.records[-1].fehler == str(ohne_orig)[:200]
    assert len(caplog.records[-1].fehler) == 200


def test_serialized_change_answers_only_a_collision_with_concurrent_change(
    session: Session,
) -> None:
    from sqlalchemy.exc import OperationalError

    from thermoctl.domain.administration import serialized_change

    with pytest.raises(ConcurrentChange):
        with serialized_change(session):
            raise OperationalError("S", {}, Exception(1213, "deadlock"))
    with pytest.raises(OperationalError):
        with serialized_change(session):
            raise OperationalError("S", {}, Exception(1146, "Table doesn't exist"))


def test_a_locking_read_answers_a_collision_but_passes_other_errors_on(
    session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    from sqlalchemy.exc import OperationalError

    import thermoctl.domain.administration as administration

    def collide(*_a: object, **_k: object) -> None:
        raise OperationalError("S", {}, Exception(1213, "deadlock"))

    def other(*_a: object, **_k: object) -> None:
        raise OperationalError("S", {}, Exception(1146, "Table doesn't exist"))

    monkeypatch.setattr(session, "execute", collide)
    with pytest.raises(ConcurrentChange):
        administration._locked(session, select(User))
    monkeypatch.setattr(session, "execute", other)
    with pytest.raises(OperationalError):
        administration._locked(session, select(User))


def test_holders_include_inactive_accounts(session: Session) -> None:
    """Inaktive zählen mit: sonst ließe sich „einziger Inhaber“ durch Deaktivieren herstellen."""
    from thermoctl.domain.administration import holders_of, is_sole_holder

    aktiv = user_with_permissions(session, "aktiv", [("user.manage", None)])
    inaktiv = user_with_permissions(session, "inaktiv", [("user.manage", None)])
    inaktiv.is_active = False
    session.flush()

    assert holders_of(session, "user.manage") == {aktiv.id, inaktiv.id}
    assert is_sole_holder(session, aktiv.id) is False
    allein = user_with_permissions(session, "allein", [("group.manage", None)])
    assert is_sole_holder(session, allein.id, "group.manage") is True


def test_the_refusal_names_the_permission_and_what_it_manages(session: Session) -> None:
    nutzer = user_with_permissions(session, "n", [("user.manage", None)])
    with pytest.raises(AdministrationError) as fehler:
        set_user_active(session, nutzer, False, actor_id=None)
    assert "Recht user.manage." in str(fehler.value)
    assert "niemand mehr Benutzer verwalten" in str(fehler.value)

    gruppen = user_with_permissions(session, "g", [("group.manage", None)])
    with pytest.raises(AdministrationError) as fehler:
        set_user_active(session, gruppen, False, actor_id=None)
    assert "Recht group.manage." in str(fehler.value)
    assert "niemand mehr Gruppen und Rechte verwalten" in str(fehler.value)


def test_deactivating_revokes_tokens_and_reactivating_does_not(session: Session) -> None:
    user_with_permissions(session, "zweiter", [("user.manage", None)])
    konto = user_with_permissions(session, "konto", [("user.manage", None)])
    token = token_with_permissions(session, konto, [("zone.read", None)])

    set_user_active(session, konto, False, actor_id=None)
    assert token.revoked_at is not None
    ereignis = session.scalar(
        select(AuditEvent).where(AuditEvent.action == "user.deactivated")
    )
    assert ereignis is not None and ereignis.detail == (
        "Token widerrufen: 1, Sitzungen beendet: 0, Passkeys entfernt: 0"
    )

    frisch = token_with_permissions(session, create_user(session, "frisch"), [("zone.read", None)])
    jemand = frisch.user_id
    nutzer = session.get(User, jemand)
    assert nutzer is not None
    nutzer.is_active = False
    session.flush()
    set_user_active(session, nutzer, True, actor_id=None)
    assert frisch.revoked_at is None
    aktiviert = session.scalar(
        select(AuditEvent).where(AuditEvent.action == "user.activated")
    )
    assert aktiviert is not None and aktiviert.detail is None


def test_unlocking_ends_what_an_earlier_lock_left_behind(session: Session) -> None:
    """Accounts locked by an older version still have live sessions and passkeys."""
    account = create_user(session, "altbestand")
    http_session, _secret = create_session(session, account, 3600)
    create_passkey(session, account)
    account.is_active = False
    session.flush()

    set_user_active(session, account, True, actor_id=None)

    assert http_session.revoked_at is not None
    assert session.scalars(select(UserPasskey)).all() == []
    event = session.scalar(select(AuditEvent).where(AuditEvent.action == "user.activated"))
    assert event is not None and event.detail == "Sitzungen beendet: 1, Passkeys entfernt: 1"


def test_activating_an_active_account_ends_nothing(session: Session) -> None:
    account = create_user(session, "laeuft")
    http_session, _secret = create_session(session, account, 3600)
    create_passkey(session, account)

    set_user_active(session, account, True, actor_id=None)

    assert http_session.revoked_at is None
    assert len(session.scalars(select(UserPasskey)).all()) == 1


def test_setting_the_same_ui_profile_again_writes_nothing(session: Session) -> None:
    from thermoctl.domain.administration import set_group_ui_profile
    from thermoctl.domain.ui_profile import WebUiProfile

    gruppe = AccessGroup(name="profil", ui_profile=WebUiProfile.ADMIN.value)
    session.add(gruppe)
    session.flush()

    set_group_ui_profile(session, gruppe, WebUiProfile.ADMIN, actor_id=None)
    assert session.scalar(
        select(AuditEvent).where(AuditEvent.action == "group.ui_profile_changed")
    ) is None

    set_group_ui_profile(session, gruppe, WebUiProfile.TENANT, actor_id=None)
    assert gruppe.ui_profile == "tenant"
    assert session.scalar(
        select(AuditEvent).where(AuditEvent.action == "group.ui_profile_changed")
    ) is not None


def test_granting_the_same_permission_twice_returns_the_existing_entry(
    session: Session,
) -> None:
    zone = create_zone(session, "bad")
    ensure_permission(session, "zone.read", zone_scoped=True)
    ensure_permission(session, "user.manage", zone_scoped=False)
    gruppe = create_group(session, name="doppelt", description=None, actor_id=None)

    anlage = grant_permission(session, gruppe, "user.manage", None, actor_id=None)
    assert grant_permission(session, gruppe, "user.manage", None, actor_id=None) is anlage
    raum = grant_permission(session, gruppe, "zone.read", zone.id, actor_id=None)
    assert grant_permission(session, gruppe, "zone.read", zone.id, actor_id=None) is raum
    andere = create_zone(session, "kueche")
    assert grant_permission(session, gruppe, "zone.read", andere.id, actor_id=None) is not raum
    assert len(session.scalars(
        select(GroupPermission).where(GroupPermission.access_group_id == gruppe.id)
    ).all()) == 3


def test_revoking_a_token_twice_changes_nothing_the_second_time(session: Session) -> None:
    from thermoctl.domain.administration import revoke_token

    token = token_with_permissions(session, create_user(session, "t"), [("zone.read", None)])
    revoke_token(session, token, actor_id=None)
    erster = token.revoked_at
    assert erster is not None
    revoke_token(session, token, actor_id=None)
    assert token.revoked_at == erster
    assert len(session.scalars(
        select(AuditEvent).where(AuditEvent.action == "token.revoked")
    ).all()) == 1


def test_mixed_plant_wide_and_zone_permissions_can_be_set_together(session: Session) -> None:
    """Dasselbe Recht ganz und für einen Raum: Sortieren darf nicht an None/int scheitern."""
    zone = create_zone(session, "bad")
    ensure_permission(session, "zone.read", zone_scoped=True)
    gruppe = create_group(session, name="gemischt", description=None, actor_id=None)

    wanted = {("zone.read", None), ("zone.read", zone.id)}
    assert set_group_permissions(session, gruppe, wanted, actor_id=None) == (2, 0)
    assert set_group_permissions(session, gruppe, set(), actor_id=None) == (0, 2)


def test_the_refusal_names_the_first_of_two_guarded_permissions(session: Session) -> None:
    beides = user_with_permissions(
        session, "beides", [("user.manage", None), ("group.manage", None)]
    )
    with pytest.raises(AdministrationError) as fehler:
        set_user_active(session, beides, False, actor_id=None)
    assert "Recht user.manage." in str(fehler.value)
    assert "Benutzer verwalten" in str(fehler.value)


def test_a_two_argument_sqlite_error_is_read_by_its_first_argument() -> None:
    from sqlalchemy.exc import OperationalError

    import thermoctl.domain.administration as administration

    assert administration.is_collision(
        OperationalError("S", {}, Exception("database is locked", "Zusatz"))
    )
    assert not administration.is_collision(
        OperationalError("S", {}, Exception("anderes", "database is locked"))
    )


def test_deactivating_an_account_ends_its_sessions_for_good(session: Session) -> None:
    from thermoctl.domain.credentials.sessions import create_session, resolve_session

    user = create_user(session, "ausgezogen")
    _entry, cookie = create_session(session, user, 3600)
    assert resolve_session(session, cookie) is not None

    set_user_active(session, user, False, actor_id=None)
    assert resolve_session(session, cookie) is None
    set_user_active(session, user, True, actor_id=None)

    assert resolve_session(session, cookie) is None


def test_changing_a_group_deleted_meanwhile_is_a_concurrent_change(
    session: Session, caplog: pytest.LogCaptureFixture
) -> None:
    """The group was loaded, then somebody else deleted it: the `UPDATE` matches no row.

    SQLAlchemy reports that as `StaleDataError`, not as a database error; without the
    guard the request ended in a 500.
    """
    group = create_group(session, name="Gone", description=None, actor_id=None)
    session.commit()
    session.execute(
        delete(AccessGroup).where(AccessGroup.id == group.id),
        execution_options={"synchronize_session": False},
    )

    from thermoctl.domain.ui_profile import WebUiProfile

    with pytest.raises(ConcurrentChange), serialized_change(session):
        set_group_ui_profile(session, group, WebUiProfile.TENANT, actor_id=None)

    (record,) = [r for r in caplog.records if r.name == "thermoctl.domain.administration"]
    assert record.getMessage() == "Concurrent administration change rejected"
    assert "access_group" in record.__dict__["error"]
