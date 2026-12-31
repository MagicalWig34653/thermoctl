from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from thermoctl.db.base import utcnow
from thermoctl.db.models.credential import ApiToken, ApiTokenPermission
from thermoctl.db.models.device import ZoneDevice, ZoneTemperatureSource
from thermoctl.db.models.identity import (
    AccessGroup,
    GroupPermission,
    User,
    UserAccessGroup,
)
from thermoctl.db.models.lookup import Permission
from thermoctl.db.models.zone import Zone
from thermoctl.domain.principal import Principal
from thermoctl.domain.ui_profile import (
    DEFAULT_PROFILE,
    WebUiProfile,
    combined_profile,
    parse_profile,
)


class Forbidden(Exception):
    """This action is not permitted for this principal."""


def _user_permissions(session: Session, user: User) -> frozenset[tuple[str, int | None]]:
    if not user.is_active:
        return frozenset()
    rows = session.execute(
        select(Permission.code, GroupPermission.zone_id)
        .join(GroupPermission, GroupPermission.permission_id == Permission.id)
        .join(
            UserAccessGroup,
            UserAccessGroup.access_group_id == GroupPermission.access_group_id,
        )
        .where(UserAccessGroup.user_id == user.id)
    ).all()
    return frozenset((code, zone_id) for code, zone_id in rows)


def _user_profile(session: Session, user: User) -> WebUiProfile:
    """Das UI-Profil eines Benutzers aus den Profilen seiner Gruppen.

    Ein inaktiver Benutzer bekommt gar keine Oberfläche zu sehen (die Anmeldung
    lehnt ihn ab); der Vorgabewert hier ist deshalb keine Aussage über ihn, sondern
    nur ein definierter Wert für einen Principal, der ohnehin nichts darf.
    """
    if not user.is_active:
        return DEFAULT_PROFILE
    rows = session.execute(
        select(AccessGroup.ui_profile)
        .join(UserAccessGroup, UserAccessGroup.access_group_id == AccessGroup.id)
        .where(UserAccessGroup.user_id == user.id)
    ).all()
    return combined_profile([parse_profile(value) for (value,) in rows])


def principal_for_user(session: Session, user: User) -> Principal:
    return Principal(
        user_id=user.id,
        token_id=None,
        grants=_user_permissions(session, user),
        ui_profile=_user_profile(session, user),
    )


def principal_for_token(session: Session, token: ApiToken) -> Principal:
    """A token's scope is always the intersection with the owner's permissions.

    At runtime, not just at issuance: if the owner later loses a permission, the
    token loses it too.
    """
    now = utcnow()
    if token.revoked_at is not None or (
        token.expires_at is not None and token.expires_at <= now
    ):
        return Principal(user_id=token.user_id, token_id=token.id, grants=frozenset())

    owner = session.get(User, token.user_id)
    if owner is None:
        return Principal(user_id=token.user_id, token_id=token.id, grants=frozenset())
    from_owner = _user_permissions(session, owner)
    # Ein Token erbt das Profil seines Besitzers, wie es auch dessen Rechte erbt. Für
    # REST und MCP spielt es keine Rolle -- dort wird kein HTML gerendert -- wohl aber
    # für den Kiosk, dessen Principal über denselben Weg entsteht.
    profile = _user_profile(session, owner)

    rows = session.execute(
        select(Permission.code, ApiTokenPermission.zone_id)
        .join(ApiTokenPermission, ApiTokenPermission.permission_id == Permission.id)
        .where(ApiTokenPermission.api_token_id == token.id)
    ).all()
    from_token = frozenset((code, zone_id) for code, zone_id in rows)

    effective = {
        (code, zone_id)
        for code, zone_id in from_token
        if (code, zone_id) in from_owner or (code, None) in from_owner
    }
    return Principal(
        user_id=token.user_id,
        token_id=token.id,
        grants=frozenset(effective),
        ui_profile=profile,
    )


# The permissions, sorted by area the way a human looks for them -- not alphabetically
# by code. The interface used to show a flat list of sixteen entries of the form
# "zone.read - see zones and their state"; anyone setting up a group had to read
# through all sixteen and assign them one by one.
#
# The grouping lives here and not in the template: a new permission should stand out
# as long as nobody has assigned it to anything yet. `test_authz.py` checks that every
# permission from PERMISSIONS appears exactly once.
PERMISSION_AREAS: list[tuple[str, str, list[str]]] = [
    (
        "Sehen und bedienen",
        "Was im Alltag gebraucht wird.",
        [
            "zone.read", "setpoint.write", "override.create", "override.cancel",
            "report.create", "meter.read",
        ],
    ),
    (
        "Zonen und Zeitpläne",
        "Die Anlage umbauen statt sie zu bedienen.",
        ["zone.manage", "schedule.manage", "mode.manage"],
    ),
    (
        "Geräte",
        "Sensoren, Ventile und ihre Zuordnung zu Zonen, dazu die Wasserzähler.",
        ["device.read", "device.manage", "meter.manage"],
    ),
    (
        "Betrieb der Anlage",
        "Globale Vorgaben und die gespeicherte Freigabe. Erst nach einem Neustart "
        "gehen Sollwerte an selbstregelnde Thermostatventile und Ein/Aus-Befehle "
        "an gewöhnliche Aktoren. Das Recht für die Fernüberwachung liest nur "
        "den Betriebszustand und ändert nichts. Die Stellprobe schaltet einen "
        "Ausgang höchstens 5 Minuten ein, nur bei eingeschalteter Regelung.",
        [
            "setting.manage", "control.arm", "control.disarm", "vacation.manage",
            "health.read", "control.probe",
        ],
    ),
    (
        "Benutzer und Zugang",
        "Wer sich anmelden darf und wer was sehen kann.",
        ["user.manage", "group.manage", "token.self", "token.manage", "audit.read"],
    ),
]


def has_permission(principal: Principal, code: str, zone_id: int | None = None) -> bool:
    """A plant-wide permission covers every zone, a zone-scoped one only its own.

    The reverse is explicitly not true: whoever is allowed only the bathroom is not
    allowed 'everywhere'.
    """
    if (code, None) in principal.grants:
        return True
    if zone_id is None:
        return False
    return (code, zone_id) in principal.grants


def require(principal: Principal, code: str, zone_id: int | None = None) -> None:
    if not has_permission(principal, code, zone_id):
        # `is not None` and not `if zone_id`: an id of 0 would otherwise be treated as
        # "no zone". Today both databases assign ids starting at 1, but that assumption
        # is not written down anywhere — and in an error message explaining a denied
        # permission, a missing zone reference would be misleading.
        extra = f" für Zone {zone_id}" if zone_id is not None else ""
        raise Forbidden(f"Recht {code} fehlt{extra}")


def visible_zones(session: Session, principal: Principal, code: str) -> list[Zone]:
    """The zones a principal with this permission is allowed to see.

    Every listing and every API response goes through here. This is the spot where
    zone-scoped permissions silently leak if someone forgets to check them anywhere —
    which is why it lives in the domain logic and not in the adapters.
    """
    if (code, None) in principal.grants:
        return list(session.scalars(select(Zone).order_by(Zone.sort_order, Zone.name)))
    allowed = {
        zone_id for assigned_code, zone_id in principal.grants
        if assigned_code == code and zone_id is not None
    }
    if not allowed:
        return []
    return list(
        session.scalars(
            select(Zone).where(Zone.id.in_(allowed)).order_by(Zone.sort_order, Zone.name)
        )
    )


def visible_zone(
    session: Session, principal: Principal, zone_id: int, code: str = "zone.read"
) -> Zone | None:
    """The one room lookup: unknown and not visible are both ``None``.

    Every adapter turns that into its own "not found", so a response never reveals
    whether a room exists.
    """
    return next((z for z in visible_zones(session, principal, code) if z.id == zone_id), None)


def hidden_device_ids(session: Session, principal: Principal) -> set[int]:
    """Geräte, die der Principal nicht sehen darf: solche, die nur in Zonen hängen, für die
    er kein `device.read` hat. Mit anlagenweitem `device.read` ist nichts verborgen; ein Gerät
    ohne jede Zone (noch nirgends zugeordnet) verrät nichts über einen fremden Raum und
    bleibt sichtbar -- sonst ließe es sich in der Karte nie erstmals zuordnen.

    Wer ein Gerät über seine Kennung annimmt, behandelt ein verborgenes wie ein unbekanntes."""
    if has_permission(principal, "device.read"):
        return set()
    visible = {z.id for z in visible_zones(session, principal, "device.read")}
    mine: set[int] = set()
    elsewhere: set[int] = set()
    for zone_id, device_id in session.execute(select(ZoneDevice.zone_id, ZoneDevice.device_id)):
        (mine if zone_id in visible else elsewhere).add(device_id)
    for zone_id, device_id in session.execute(
        select(ZoneTemperatureSource.zone_id, ZoneTemperatureSource.device_id)
    ):
        (mine if zone_id in visible else elsewhere).add(device_id)
    return elsewhere - mine


@dataclass(frozen=True)
class ZoneScope:
    """Wie weit ein raumbezogenes Recht reicht: über die ganze Anlage oder nur über Räume.

    `zone_ids is None` heißt anlagenweit (alles, auch Einträge ohne Raumbezug); sonst die
    Räume, für die das Recht vergeben ist. Eine leere Menge kommt nicht vor:
    `permission_scope` liefert dann `None`.
    """

    zone_ids: frozenset[int] | None

    @property
    def plant_wide(self) -> bool:
        return self.zone_ids is None

    def covers(self, zone_id: int | None) -> bool:
        """Liegt ein Eintrag in diesem Bereich? Einträge ohne Raum (`None`) nur anlagenweit."""
        if self.zone_ids is None:
            return True
        return zone_id is not None and zone_id in self.zone_ids


def permission_scope(principal: Principal, code: str) -> ZoneScope | None:
    """Der Bereich, in dem der Principal das Recht hält -- `None`, wenn gar nicht.

    Anlagenweit hat Vorrang vor Raumvergaben (wie in `has_permission`).
    """
    if (code, None) in principal.grants:
        return ZoneScope(None)
    zone_ids = frozenset(
        zone_id for assigned_code, zone_id in principal.grants
        if assigned_code == code and zone_id is not None
    )
    return ZoneScope(zone_ids) if zone_ids else None


def require_scope(principal: Principal, code: str) -> ZoneScope:
    """Wie `require`, aber für Ansichten, die sich auf die erlaubten Räume beschränken."""
    scope = permission_scope(principal, code)
    if scope is None:
        raise Forbidden(f"Recht {code} fehlt")
    return scope

