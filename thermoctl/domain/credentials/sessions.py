from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from thermoctl.db.base import utcnow
from thermoctl.db.models.credential import Session_
from thermoctl.db.models.identity import User
from thermoctl.domain.credentials.secrets import hash_secret, new_secret
from thermoctl.domain.setting_row import read_setting

COOKIE_NAME = "thermoctl_session"

# Matches the column default of `setting.session_lifetime_seconds`: fallback for
# the period during which the settings row does not exist yet (before the setup
# wizard from task 19).
DEFAULT_SESSION_LIFETIME_S = 60 * 60 * 24 * 14


def session_lifetime_s(session: Session) -> int:
    """Reads the configured session lifetime from the settings row.

    Falls back to ``DEFAULT_SESSION_LIFETIME_S`` as long as setup has not run yet
    and the row is therefore missing.
    """
    settings = read_setting(session)
    if settings is None:
        return DEFAULT_SESSION_LIFETIME_S
    return settings.session_lifetime_seconds


def create_session(
    session: Session, user: User, lifetime_s: int,
    user_agent: str | None = None, ip: str | None = None,
) -> tuple[Session_, str]:
    """Creates a session and returns it along with the plaintext secret for the cookie.

    Only the hash is stored — reading the database does not let you log in with it.
    """
    secret = new_secret()
    entry = Session_(
        user_id=user.id,
        token_hash=hash_secret(secret),
        expires_at=utcnow() + timedelta(seconds=lifetime_s),
        user_agent=user_agent[: Session_.user_agent.type.length] if user_agent else user_agent,
        ip_address=ip,
    )
    session.add(entry)
    session.flush()
    return entry, secret


LAST_SEEN_RESOLUTION = timedelta(seconds=60)


def resolve_session(session: Session, cookie_value: str) -> Session_ | None:
    entry = session.scalar(
        select(Session_).where(Session_.token_hash == hash_secret(cookie_value))
    )
    if entry is None or entry.revoked_at is not None or entry.expires_at <= utcnow():
        return None
    now = utcnow()
    # Not on every request: a write per request makes two parallel requests of the same
    # session contend for the row (SQLite: "database is locked", reported by the Svelte
    # app, which loads several resources at once). The session list shows the minute.
    if now - entry.last_seen_at >= LAST_SEEN_RESOLUTION:
        entry.last_seen_at = now
    return entry


def revoke_session(session: Session, http_session: Session_) -> None:
    http_session.revoked_at = utcnow()


def revoke_all_sessions(
    session: Session, user_id: int, *, keep_id: int | None = None
) -> int:
    """Ends every live session of this user, optionally sparing one.

    Returns how many were ended. `keep_id` is for the session doing the asking: a
    password change from the browser should not log that browser out mid-action,
    while every *other* browser -- including one an attacker holds -- must lose
    access. An administrator resetting somebody else's password passes nothing and
    ends all of them.

    Expired and already revoked rows are skipped, so the returned count is the number
    of sessions that actually lost access, not the size of the table.

    The read is a *locking* read: it sees the latest committed state, not the snapshot the
    transaction took earlier, and waits for a session another transaction is just creating
    or ending. A plain read would miss the session of a login that committed after the
    snapshot -- the one that survives a password change. (MariaDB with snapshot isolation
    refuses instead of waiting, 1020; the caller turns that into "try again".) SQLite
    drops the clause: one writer at a time.
    """
    now = utcnow()
    betroffen = session.scalars(
        select(Session_)
        .where(
            Session_.user_id == user_id,
            Session_.revoked_at.is_(None),
            Session_.expires_at > now,
        )
        .with_for_update()
        .execution_options(populate_existing=True)
    ).all()
    beendet = 0
    for eintrag in betroffen:
        if keep_id is not None and eintrag.id == keep_id:
            continue
        eintrag.revoked_at = now
        beendet += 1
    session.flush()
    return beendet
