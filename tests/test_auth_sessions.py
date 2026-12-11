from datetime import UTC, datetime

from sqlalchemy.orm import Session

from thermoctl.domain.credentials.sessions import (
    DEFAULT_SESSION_LIFETIME_S,
    create_session,
    resolve_session,
    session_lifetime_s,
)


def test_the_missing_settings_fallback_is_exactly_fourteen_days(session: Session) -> None:
    assert DEFAULT_SESSION_LIFETIME_S == 14 * 24 * 60 * 60
    assert session_lifetime_s(session) == 1_209_600


def test_a_session_expires_at_the_exact_boundary(
    session: Session, user, monkeypatch
) -> None:
    boundary = datetime(2026, 9, 2, 12, tzinfo=UTC)
    _entry, secret = create_session(session, user, 60)
    _entry.expires_at = boundary
    session.flush()
    monkeypatch.setattr("thermoctl.domain.credentials.sessions.utcnow", lambda: boundary)

    assert resolve_session(session, secret) is None


def test_unknown_and_revoked_sessions_are_both_rejected(session: Session, user) -> None:
    assert resolve_session(session, "unknown-session-secret") is None

    entry, secret = create_session(session, user, 60)
    entry.revoked_at = datetime.now(UTC)
    session.flush()

    assert resolve_session(session, secret) is None


def test_last_seen_is_written_only_after_the_resolution(
    session: Session, user, monkeypatch
) -> None:
    from datetime import timedelta

    from thermoctl.domain.credentials.sessions import LAST_SEEN_RESOLUTION

    entry, secret = create_session(session, user, 3600)
    start = entry.last_seen_at
    clock = [start + timedelta(seconds=30)]
    monkeypatch.setattr("thermoctl.domain.credentials.sessions.utcnow", lambda: clock[0])

    resolve_session(session, secret)
    assert entry.last_seen_at == start  # too soon: no write, no row contention

    clock[0] = start + LAST_SEEN_RESOLUTION
    resolve_session(session, secret)
    assert entry.last_seen_at == start + LAST_SEEN_RESOLUTION  # exactly at the limit


def test_the_last_seen_resolution_is_exactly_one_minute() -> None:
    from datetime import timedelta

    from thermoctl.domain.credentials.sessions import LAST_SEEN_RESOLUTION

    assert LAST_SEEN_RESOLUTION == timedelta(seconds=60)


def test_revoke_all_sessions_ends_only_live_sessions_of_that_user(
    session: Session, user, monkeypatch
) -> None:
    from datetime import timedelta

    from tests.helpers import create_user
    from thermoctl.domain.credentials.sessions import revoke_all_sessions

    jetzt = datetime(2026, 12, 11, 12, tzinfo=UTC)
    monkeypatch.setattr("thermoctl.domain.credentials.sessions.utcnow", lambda: jetzt)
    a, _ = create_session(session, user, 3600)
    b, _ = create_session(session, user, 3600)
    abgelaufen, _ = create_session(session, user, 3600)
    abgelaufen.expires_at = jetzt  # genau jetzt: gilt nicht mehr
    schon_beendet, _ = create_session(session, user, 3600)
    schon_beendet.revoked_at = jetzt - timedelta(hours=1)
    fremder = create_user(session, "fremder")
    fremde, _ = create_session(session, fremder, 3600)
    session.flush()

    assert revoke_all_sessions(session, user.id) == 2
    assert a.revoked_at == jetzt and b.revoked_at == jetzt
    assert abgelaufen.revoked_at is None
    assert schon_beendet.revoked_at == jetzt - timedelta(hours=1)
    assert fremde.revoked_at is None


def test_revoke_all_sessions_spares_the_asking_session(session: Session, user) -> None:
    from thermoctl.domain.credentials.sessions import revoke_all_sessions

    eigene, _ = create_session(session, user, 3600)
    andere, _ = create_session(session, user, 3600)

    assert revoke_all_sessions(session, user.id, keep_id=eigene.id) == 1
    assert eigene.revoked_at is None
    assert andere.revoked_at is not None
    assert revoke_all_sessions(session, user.id, keep_id=eigene.id) == 0
