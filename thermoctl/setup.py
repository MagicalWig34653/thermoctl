import logging
from datetime import timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import select
from sqlalchemy.orm import Session

from thermoctl.db.base import utcnow
from thermoctl.db.models.credential import SetupToken
from thermoctl.db.models.identity import (
    AccessGroup,
    GroupPermission,
    User,
    UserAccessGroup,
)
from thermoctl.db.models.lookup import Permission
from thermoctl.db.models.operations import Setting
from thermoctl.db.models.zone import SetpointMode
from thermoctl.domain.credentials.passwords import hash_password
from thermoctl.domain.credentials.secrets import hash_secret, new_secret
from thermoctl.domain.sensor_failure_policy import migration_default_profile_id
from thermoctl.domain.ui_profile import DEFAULT_PROFILE, WebUiProfile

log = logging.getLogger(__name__)

# Examples, freely changeable after setup. Empty list means 'all permissions'.
EXAMPLE_GROUPS: dict[str, list[str]] = {
    "Verwaltung": [],
    "Bedienung": ["zone.read", "setpoint.write", "override.create", "override.cancel",
                  "token.self"],
    "Nur lesen": ["zone.read", "device.read"],
    "Integration": ["zone.read"],
    # Die Vorlage für eine Wohnung. Bewusst **ohne** jedes Recht: welche Zonen ein
    # Mieter sehen und bedienen darf, ist die eine Angabe, die niemand raten kann --
    # und ein anlagenweites `zone.read` in einer Vorlage wäre genau der Fehler, gegen
    # den die zonenbezogenen Rechte überhaupt eingeführt wurden. Die Verwaltung trägt
    # nach der Einrichtung die Zonen dieser Wohnung ein. Der Unterschied zu den
    # anderen Vorlagen liegt allein im UI-Profil (siehe `EXAMPLE_GROUP_PROFILES`).
    "Wohnung": [],
}

# Rights no example group gets, not even "Verwaltung": consumption says who is at home.
# Whoever manages groups assigns it under "Personen & Rechte".
NEVER_PRESET: frozenset[str] = frozenset({"meter.read"})

# Welche Oberfläche die Beispielgruppen bekommen. Alles, was nicht hier steht, ist
# `admin` -- derselbe Vorgabewert wie in der Migration für bestehende Installationen.
EXAMPLE_GROUP_PROFILES: dict[str, WebUiProfile] = {
    "Wohnung": WebUiProfile.TENANT,
}

# The setup token is the one secret this project deliberately writes to the log --
# it is the only channel through which the operator receives it. What made that
# worse than it had to be was that the token never expired: one read out of an old
# log, or out of a forwarded log aggregation, still created the first administrator
# weeks later. An hour is plenty for the person who just started the container and
# useless to anyone reading the log afterwards. Expired means a restart issues a
# fresh one.
SETUP_TOKEN_LIFETIME = timedelta(hours=1)

BUILTIN_MODES = [("tag", "Tag", 0), ("nacht", "Nacht", 1), ("frostschutz", "Frostschutz", 2)]


class InvalidTimezone(ValueError):
    """The timezone name is not one the system knows -- a correctable input."""


def _check_timezone(name: str) -> None:
    # An unknown name stored in the settings would make every later `ZoneInfo(...)`
    # call (schedule, history) fail; it is cheaper to refuse it here, before anything
    # is written. `ZoneInfo` also rejects absolute or path-like keys with ValueError.
    try:
        ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise InvalidTimezone("Diese Zeitzone ist nicht bekannt.") from exc


def setup_needed(session: Session) -> bool:
    return session.scalar(select(User.id).limit(1)) is None


def create_setup_token(session: Session) -> str:
    """Generates a one-time token, stores its hash, and returns the plaintext.

    The caller writes it to the log. Without this protection, in the unfavorable
    case, whoever finds the setup page first on the network wins.
    """
    plaintext = new_secret()
    session.add(SetupToken(token_hash=hash_secret(plaintext)))
    session.flush()
    return plaintext


def run_setup(
    session: Session, *, username: str, display_name: str, password: str,
    timezone_name: str, token: str,
) -> User:
    """Creates the first administrator, the example groups, and the settings row."""
    if not setup_needed(session):
        raise PermissionError("Die Einrichtung ist bereits abgeschlossen.")
    marker = session.scalar(
        select(SetupToken).where(
            SetupToken.token_hash == hash_secret(token),
            SetupToken.consumed_at.is_(None),
            SetupToken.created_at > utcnow() - SETUP_TOKEN_LIFETIME,
        )
    )
    if marker is None:
        # One message for invalid, consumed and expired alike: which of the three
        # it was is not something a caller without the token should learn.
        raise PermissionError(
            "Ungueltiges, verbrauchtes oder abgelaufenes Einrichtungs-Token."
        )

    # Correctable input is validated before any part of the setup is created. The
    # view deliberately catches PasswordTooShort; later writes must therefore not
    # accidentally get committed as if the request had succeeded.
    password_hash = hash_password(password)
    _check_timezone(timezone_name)
    default_profile_id = migration_default_profile_id(session)

    for code, name, order in BUILTIN_MODES:
        if session.scalar(select(SetpointMode).where(SetpointMode.code == code)) is None:
            session.add(
                SetpointMode(code=code, name=name, sort_order=order, is_builtin=True)
            )
    session.flush()

    alle = {p.code: p for p in session.scalars(select(Permission))}
    groups: dict[str, AccessGroup] = {}
    for name, codes in EXAMPLE_GROUPS.items():
        group = AccessGroup(
            name=name,
            is_builtin=True,
            ui_profile=EXAMPLE_GROUP_PROFILES.get(name, DEFAULT_PROFILE).value,
        )
        session.add(group)
        session.flush()
        groups[name] = group
        # `codes or alle` hieße für die leere Liste "alle Rechte". Für "Verwaltung"
        # ist das gemeint, für "Wohnung" ausdrücklich nicht -- eine Mietervorlage mit
        # allen Rechten wäre das Gegenteil dessen, wozu sie da ist.
        # A list, not a set difference: the rows are written in catalogue order.
        every = [code for code in alle if code not in NEVER_PRESET]
        for code in codes or (() if name in EXAMPLE_GROUP_PROFILES else every):
            session.add(
                GroupPermission(access_group_id=group.id, permission_id=alle[code].id,
                                zone_id=None)
            )

    user_record = User(username=username, display_name=display_name, password_hash=password_hash)
    session.add(user_record)
    session.flush()
    session.add(
        UserAccessGroup(user_id=user_record.id, access_group_id=groups["Verwaltung"].id)
    )

    frost = session.scalar(select(SetpointMode).where(SetpointMode.code == "frostschutz"))
    # Cannot be None after BUILTIN_MODES is created above -- only here for mypy
    # strict, which doesn't know a narrower return type for `scalar()`.
    assert frost is not None
    session.add(Setting(
        id=1, timezone=timezone_name, frost_protection_mode_id=frost.id,
        sensor_failure_default_profile_id=default_profile_id,
    ))

    marker.consumed_at = utcnow()
    session.flush()
    log.info("Einrichtung abgeschlossen", extra={"username": username})
    return user_record
