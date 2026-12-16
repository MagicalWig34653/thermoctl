"""Same-origin-JSON-Vertrag für die Svelte-Oberfläche (`/ui-api/`).

Eigener Router und nicht `/api/v1`: Jener ist ausschließlich Bearer-Token-
authentifiziert und bleibt es. Hier gilt die Browser-Sitzung (Cookie) samt
CSRF-Prüfung bei jeder Änderung; jede Antwort wird aus dem Principal des
Aufrufs berechnet. Navigation ist Darstellung -- jeder spätere Endpunkt dieses
Routers prüft Rechte erneut.

Fremde Räume erscheinen nirgends: Der Bootstrap nennt nur Zonen, die der
Principal mit `zone.read` sehen darf (`visible_zones`).
"""

from typing import Annotated

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from sqlalchemy.orm import Session

from thermoctl.auth.csrf import CSRF_COOKIE_NAME
from thermoctl.auth.dependencies import csrf_protection, current_principal, get_session
from thermoctl.domain.administration import ConcurrentChange, serialized_change
from thermoctl.domain.authz import has_permission, visible_zones
from thermoctl.domain.credentials.sessions import COOKIE_NAME, resolve_session, revoke_session
from thermoctl.domain.principal import Principal
from thermoctl.domain.setting_row import read_setting
from thermoctl.web.navigation import visible_navigation
from thermoctl.web.shared.login import ERROR_MESSAGE, attempt_login, set_session_cookies
from thermoctl.web.urls import cookie_path, safe_return_to

_CONCURRENT_LOGOUT = (
    "Gleichzeitig hat jemand anderes etwas an dieser Sitzung geändert. "
    "Sie sind noch angemeldet -- bitte erneut abmelden."
)

router = APIRouter(
    prefix="/ui-api", dependencies=[Depends(csrf_protection)], include_in_schema=False
)


class NavItemOut(BaseModel):
    path: str
    label: str
    section: str


class ZoneOut(BaseModel):
    id: int
    name: str
    # Darstellung, kein Riegel: ob dieses Konto den Wochenplan der Zone ändern darf
    # (`schedule.manage` je Zone). Die Wochenplan-Ansicht wählt damit zuerst einen Raum,
    # den man auch bearbeiten kann, statt blind den ersten lesbaren. Entscheiden tut
    # weiterhin der Endpunkt.
    can_edit_schedule: bool


class BootstrapOut(BaseModel):
    user_id: int
    ui_profile: str
    navigation: list[NavItemOut]
    zones: list[ZoneOut]
    # Probebetrieb-Band im Verlauf: ohne diese Angabe stünde es erst nach dem ersten Diagramm da
    # und schöbe die Seite nach unten (U29). Jede Verlaufsantwort nennt den Wert erneut.
    control_armed: bool


@router.post("/csrf-probe")
def csrf_probe() -> dict[str, bool]:
    """Wirkungsprobe der Router-weiten CSRF-Prüfung; ändert nichts."""
    return {"ok": True}


@router.get("/bootstrap")
def bootstrap(
    principal: Annotated[Principal, Depends(current_principal)],
    session: Annotated[Session, Depends(get_session, scope="function")],
) -> BootstrapOut:
    """Wer ist angemeldet, was sieht diese Person. Ohne Sitzung 401 (JSON, keine
    Weiterleitung), damit die Oberfläche selbst zur Anmeldung führen kann."""
    settings = read_setting(session)
    return BootstrapOut(
        user_id=principal.user_id,
        ui_profile=principal.ui_profile.value,
        navigation=[
            NavItemOut(path=i.path, label=i.label, section=i.section)
            for i in visible_navigation(principal)
        ],
        zones=[
            ZoneOut(
                id=z.id,
                name=z.display_name,
                can_edit_schedule=has_permission(principal, "schedule.manage", z.id),
            )
            for z in visible_zones(session, principal, "zone.read")
        ],
        control_armed=bool(settings and settings.control_armed),
    )


class LoginIn(BaseModel):
    username: str
    password: str
    # Wish of the login page where to go afterwards (e.g. back to /oauth/consent).
    # Never trusted: only `safe_return_to` decides, and only its answer goes back.
    return_to: str | None = None


@router.post("/login")
async def login(
    request: Request,
    body: LoginIn,
    session: Annotated[Session, Depends(get_session, scope="function")],
) -> JSONResponse:
    """JSON login for the app; same checks, throttle and audit as the HTML form."""
    outcome = await attempt_login(request, session, body.username, body.password)
    if outcome is None:
        return JSONResponse({"detail": ERROR_MESSAGE}, status_code=401)
    _user, secret, lifetime_s = outcome
    content: dict[str, bool | str] = {"ok": True}
    return_to = safe_return_to(body.return_to)
    if return_to is not None:
        content["return_to"] = return_to
    response = JSONResponse(content)
    set_session_cookies(response, request, secret, lifetime_s)
    return response


LOGOUT_ATTEMPTS = 3


def _end_session(session: Session, cookie_value: str) -> bool:
    """Ends the session of the cookie -- and an already ended one counts as done.

    Logging out meets the same row as everything else that ends or touches this session
    (another logout, "end the others", the time stamp of a parallel request). A collision
    rolls the transaction back and nothing is lost: the next attempt starts on a fresh
    snapshot and finds the session ended (then it is done) or still alive (then it ends it
    itself). Returns False only if the row stays contested: the answer is then "try again"
    -- never a success that leaves the session alive, and never a 500.
    """
    for _attempt in range(LOGOUT_ATTEMPTS):
        try:
            with serialized_change(session):
                http_session = resolve_session(session, cookie_value)
                if http_session is not None:
                    revoke_session(session, http_session)
            return True
        except ConcurrentChange:
            continue
    return False


@router.post("/logout")
def logout(
    request: Request, session: Annotated[Session, Depends(get_session, scope="function")]
) -> JSONResponse:
    cookie_value = request.cookies.get(COOKIE_NAME)
    if cookie_value is not None and not _end_session(session, cookie_value):
        return JSONResponse(
            {"detail": _CONCURRENT_LOGOUT, "code": "concurrent_change"}, status_code=409
        )
    response = JSONResponse({"ok": True})
    response.delete_cookie(COOKIE_NAME, path=cookie_path(request))
    response.delete_cookie(CSRF_COOKIE_NAME, path=cookie_path(request))
    return response
