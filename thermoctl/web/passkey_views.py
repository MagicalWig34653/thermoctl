"""The HTTP side of the passkey ceremonies.

Thin: the rules live in `thermoctl/domain/passkey.py`. This just receives, passes
along, and rejects uniformly.

**Every failed login looks the same** — same status, same text. Whether a credential
id is unknown, an account is locked, or a signature is wrong is in the audit log. Not
otherwise, or the responses would reveal which accounts exist.
"""

from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from fastapi.responses import JSONResponse
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from thermoctl.auth.csrf import CSRF_COOKIE_NAME, csrf_token
from thermoctl.auth.dependencies import csrf_protection, current_principal, get_session
from thermoctl.config import Settings, get_settings
from thermoctl.db.base import utcnow
from thermoctl.db.models.identity import User
from thermoctl.domain.administration import is_collision
from thermoctl.domain.credentials.sessions import COOKIE_NAME, create_session, session_lifetime_s
from thermoctl.domain.passkey import (
    PasskeyError,
    begin_authentication,
    begin_registration,
    cleanup_old_challenges,
    finish_registration,
    verify_authentication,
)
from thermoctl.domain.principal import Principal
from thermoctl.web.shared.login import TooManyAttempts, reset_failures, throttled_attempt
from thermoctl.web.urls import cookie_path, prefixed, safe_return_to

router = APIRouter(dependencies=[Depends(csrf_protection)], include_in_schema=False)

_REJECTED = "Die Anmeldung war nicht erfolgreich."


def _passkeys_an(settings: Settings) -> None:
    """Without a relying party id, these routes don't exist at all — not halfway."""
    if not settings.passkeys_available():
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Passkeys sind nicht eingerichtet.")


def _reject() -> JSONResponse:
    return JSONResponse(
        status_code=status.HTTP_401_UNAUTHORIZED,
        content={"status": "rejected", "notice": _REJECTED},
    )


@router.post("/passkey/authentication/options")
async def authentication_options(
    session: Annotated[Session, Depends(get_session, scope="function")],
) -> Response:
    """Returns the arguments for `navigator.credentials.get()`."""
    settings = get_settings()
    _passkeys_an(settings)
    # Cleanup on the side: expired challenges are worthless but do pile up.
    cleanup_old_challenges(session)
    arguments = begin_authentication(session, settings)
    # Both sign-in routes commit before they return: the connection must not stay out
    # until the request is cleaned up after the response -- see `login.attempt_login`.
    session.commit()
    return JSONResponse(arguments)


@router.post("/passkey/authentication/verify")
async def finish_authentication(
    request: Request,
    session: Annotated[Session, Depends(get_session, scope="function")],
) -> Response:
    """Receives the assertion and logs in on success."""
    settings = get_settings()
    _passkeys_an(settings)
    try:
        response: dict[str, Any] = await request.json()
    except Exception:
        return _reject()
    if not isinstance(response, dict):
        return _reject()
    # Optional wish of the Svelte login page where to go afterwards. It is taken out
    # before the assertion is verified (it is not part of it) and only ever leaves
    # again as `safe_return_to` answers it -- the client never gets its own value back.
    requested = response.pop("return_to", None)
    return_to = safe_return_to(requested) if isinstance(requested, str) else None

    # The same brake as for passwords. A passkey names no account beforehand, so the
    # counter belongs to the address. No connection is held while waiting.
    session.commit()
    key = f"passkey:{request.client.host if request.client is not None else ''}"
    try:
        async with throttled_attempt(key):
            user = verify_authentication(session, settings, response)
            reset_failures(key)
    except TooManyAttempts:
        return _reject()
    except PasskeyError:
        # The reason is already in the log; it does not go out to the caller.
        session.commit()
        return _reject()
    except OperationalError as exc:
        if not is_collision(exc):
            raise
        session.rollback()
        return _reject()

    user.last_login_at = utcnow()
    lifetime_s = session_lifetime_s(session)
    _entry, secret = create_session(
        session, user, lifetime_s,
        user_agent=request.headers.get("user-agent"),
        ip=request.client.host if request.client is not None else None,
    )
    session.commit()
    content: dict[str, str] = {"status": "signed_in", "redirect": prefixed(request, "/")}
    if return_to is not None:
        content["return_to"] = return_to
    result = JSONResponse(content)
    result.set_cookie(
        COOKIE_NAME, secret, max_age=lifetime_s,
        httponly=True, samesite="lax", secure=settings.secure_cookies,
        path=cookie_path(request),
    )
    result.set_cookie(
        CSRF_COOKIE_NAME, csrf_token(secret, settings.secret_key.get_secret_value()),
        max_age=lifetime_s, httponly=False, samesite="lax",
        secure=settings.secure_cookies,
        path=cookie_path(request),
    )
    return result


def _own_user(session: Session, principal: Principal) -> User:
    user = None if principal.user_id is None else session.get(User, principal.user_id)
    if user is None:  # pragma: no cover
        # A principal without a user is an API token, and an API token never reaches
        # these routes: they hang on the web router, which authenticates by session
        # cookie. The guard stays because "belongs to a person" is the assumption the
        # rest of this function rests on, and it should say so rather than imply it.
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Nicht angemeldet")
    return user


@router.post("/passkey/registration/options")
async def registration_arguments(
    principal: Annotated[Principal, Depends(current_principal)],
    session: Annotated[Session, Depends(get_session, scope="function")],
) -> Response:
    settings = get_settings()
    _passkeys_an(settings)
    user = _own_user(session, principal)
    return JSONResponse(begin_registration(session, settings, user))


@router.post("/passkey/registration/verify")
async def save_registration(
    request: Request,
    principal: Annotated[Principal, Depends(current_principal)],
    session: Annotated[Session, Depends(get_session, scope="function")],
) -> Response:
    settings = get_settings()
    _passkeys_an(settings)
    user = _own_user(session, principal)
    try:
        payload: dict[str, Any] = await request.json()
    except Exception:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Unlesbare Antwort") from None

    label = str(payload.pop("label", "") or "")
    try:
        entry = finish_registration(
            session, settings, user, payload, label
        )
    except PasskeyError as exc:
        # The reason is allowed to go out here: the caller is logged in and is
        # registering their own key — an incomprehensible rejection would only be a
        # nuisance here, without protecting anything.
        return JSONResponse(
            status_code=status.HTTP_400_BAD_REQUEST,
            content={"status": "rejected", "notice": str(exc)},
        )
    return JSONResponse({"status": "saved", "label": entry.label})
