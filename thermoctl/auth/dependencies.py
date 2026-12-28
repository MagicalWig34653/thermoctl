import logging
from collections.abc import Iterator
from typing import Annotated

from fastapi import Depends, HTTPException, Request, status
from sqlalchemy.exc import DBAPIError, IntegrityError, OperationalError
from sqlalchemy.orm import Session

from thermoctl.auth.csrf import CSRF_FIELD_NAME, CSRF_HEADER, check_csrf
from thermoctl.config import get_settings
from thermoctl.db.models.credential import Session_
from thermoctl.db.models.identity import User
from thermoctl.domain.administration import is_collision
from thermoctl.domain.authz import principal_for_user
from thermoctl.domain.credentials.sessions import COOKIE_NAME, resolve_session
from thermoctl.domain.principal import Principal

_NICHT_ANGEMELDET = "Nicht angemeldet"


CONCURRENT_CHANGE = (
    "Gleichzeitig wurde etwas geändert. Es wurde nichts gespeichert -- "
    "bitte neu laden und erneut versuchen."
)


class NotLoggedIn(HTTPException):
    """401 for a protected page without a valid session.

    A subclass of its own so `app.py` can send a *browser* to the login form and leave
    everything else -- REST, MCP, scripted requests -- with the plain 401
    it always got. Anything that catches `HTTPException` keeps working unchanged.
    """

    def __init__(self) -> None:
        super().__init__(status_code=status.HTTP_401_UNAUTHORIZED, detail=_NICHT_ANGEMELDET)


def get_session(request: Request) -> Iterator[Session]:
    """Provides a database session for the duration of the request.

    Committed if the request runs through without error, otherwise rolled back. The
    session factory sits on ``app.state`` — ``create_app()`` sets it up on startup.

    Every use declares ``scope="function"``: the commit then runs before the response is
    sent, so a write that does not reach the database is not reported as 200 (FastAPI
    would otherwise run it afterwards, where an error is lost). A failing commit that is
    the loser of a concurrent change (deadlock, lock timeout) answers 409 like the
    endpoints' own collision handling; any other failure is a 500.
    """
    factory = request.app.state.session_factory
    http_session = factory()
    try:
        yield http_session
        try:
            http_session.commit()
        except DBAPIError as exc:
            if is_collision(exc):
                raise HTTPException(
                    status.HTTP_409_CONFLICT,
                    CONCURRENT_CHANGE,
                ) from exc
            raise
    except Exception:
        http_session.rollback()
        raise
    finally:
        http_session.close()


log = logging.getLogger(__name__)

_RESOLVE_ATTEMPTS = 3


def _resolve_session(session: Session, cookie_value: str) -> Session_ | None:
    """`resolve_session`, with its time stamp written right here, where a collision can be met.

    Resolving a cookie may write `last_seen_at` into the session's row (at most once a
    minute). That row is the very one another request of the account ends, logs out or
    touches at the same moment -- and left to the next query's autoflush, the collision
    (1020/1213 on MariaDB) came out of this dependency as a 500, before any endpoint's own
    handling. A collision rolls the transaction back, nothing is lost: the next attempt
    reads what the other one left -- the session ended (then it is gone, 401, as for any
    ended session) or touched (then there is nothing left to write).

    Where every attempt collides (SQLite: the control loop keeps the write lock, and a
    request that has read is refused at once), the session is read once more and the time
    stamp is left for a later request. It is bookkeeping for the session list; no expiry
    depends on it, and a page must not fail to load over it (U18: the cluster view).
    """
    for _attempt in range(_RESOLVE_ATTEMPTS):
        entry = resolve_session(session, cookie_value)
        if entry is None:
            return None
        try:
            session.flush()
        except (OperationalError, IntegrityError) as exc:
            if not is_collision(exc):
                raise
            session.rollback()
            collision = str(exc.orig)[:200]
            continue
        return entry
    log.warning(
        "Zeitstempel der Sitzung nicht gespeichert, Datenbank belegt",
        extra={"fehler": collision},
    )
    entry = resolve_session(session, cookie_value)
    if entry is not None:
        session.expire(entry)  # drops the pending time stamp; nothing left to flush
    return entry


def current_principal(
    request: Request, session: Annotated[Session, Depends(get_session, scope="function")]
) -> Principal:
    """FastAPI dependency for protected routes: resolves the session cookie.

    If the cookie is missing, unknown, expired or revoked, or the associated user is
    inactive, this responds uniformly with 401 — the same response for every one of
    these cases, for the same reason as for the login itself.
    """
    cookie_value = request.cookies.get(COOKIE_NAME)
    if cookie_value is None:
        raise NotLoggedIn()

    http_session = _resolve_session(session, cookie_value)
    if http_session is None:
        raise NotLoggedIn()
    # For "which of these sessions is mine": resolving the cookie a second time would set
    # the time stamp again, to be autoflushed where nobody meets the collision.
    request.state.session_id = http_session.id

    user = session.get(User, http_session.user_id)
    if user is None or not user.is_active:
        raise NotLoggedIn()

    # For the header bar, which should carry the logged-in name on every page (see
    # `_angemeldeter_benutzer` in thermoctl/web/__init__.py). Set here rather than in
    # every view: otherwise the bar carries the name only where some view happened to
    # think of it.
    request.state.user = user
    principal = principal_for_user(session, user)
    # Templates need the very same effective grants as the endpoint.  Keeping the
    # resolved principal on the request avoids a second database query and, more
    # importantly, avoids a second implementation of token/group intersection.
    request.state.principal = principal
    return principal


# Safe methods change nothing and therefore need no CSRF proof. Without this
# exception, `csrf_schutz` could not be hung on an entire router — every ordinary
# page request from the browser sends the cookie, but no header.
_SICHERE_METHODEN = frozenset({"GET", "HEAD", "OPTIONS", "TRACE"})

# The two routes that lead *out* of a stale page. They must never be the ones that a
# stale token blocks -- otherwise a browser tab that sat open too long is in a dead
# end: every form is refused, logging out is refused, and logging in again is refused
# too as long as the old session cookie is still around. Reported from use, and the
# only escape was deleting exactly the right cookie by hand.
_RECOVERY_PATHS = frozenset({"/ui-api/login", "/ui-api/logout"})


class StalePage(Exception):
    """A browser sent a state-changing request carrying an outdated CSRF token.

    Not an ordinary 403: the request was not forbidden because the caller lacks a
    permission, but because the page it came from is older than the session it is
    talking to. The answer belongs to the person in front of the browser, so
    `app.py` turns this into something readable -- and on a recovery path into the
    way out.
    """

    def __init__(self, *, recovery: bool) -> None:
        super().__init__("Ungültiges CSRF-Token")
        self.recovery = recovery


async def csrf_protection(request: Request) -> None:
    """Shared dependency for every state-changing route of the UI.

    If the request carries a session cookie, it must bring the matching token in the
    ``X-CSRF-Token`` header or a form field. The latter keeps ordinary HTML forms
    operable without JavaScript; a foreign origin can read neither value.

    Without a session cookie the protection does not apply: there is then nothing
    that a foreign origin could send along unnoticed. This covers the login itself
    and setup, which is secured via the one-time token, as well as the REST API,
    which only ever evaluates bearer tokens.

    A failed check does not raise a plain 403 but `StalePage` -- see there for why
    logging in and out have to survive an outdated token.

    Hung as ``dependencies=[Depends(csrf_schutz)]`` on the router, not on the
    individual route: a route added later is thereby protected automatically,
    instead of relying on someone remembering to do it. `tests/test_csrf.py` checks
    this.
    """
    if request.method in _SICHERE_METHODEN:
        return
    cookie_value = request.cookies.get(COOKIE_NAME)
    if cookie_value is None:
        return
    settings = get_settings()
    submitted = request.headers.get(CSRF_HEADER)
    if submitted is None:
        form = await request.form()
        value = form.get(CSRF_FIELD_NAME)
        submitted = value if isinstance(value, str) else None
    if not check_csrf(submitted, cookie_value, settings.secret_key.get_secret_value()):
        raise StalePage(recovery=request.url.path in _RECOVERY_PATHS)
