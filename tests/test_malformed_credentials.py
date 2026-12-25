"""Unreadable credentials get the ordinary refusal, never a server error."""

from sqlalchemy.orm import Session

from tests.helpers import create_user, user_with_permissions
from thermoctl.auth.csrf import check_csrf
from thermoctl.domain.authz import principal_for_user
from thermoctl.domain.credentials.passwords import hash_password, verify_password
from thermoctl.domain.credentials.secrets import hash_secret
from thermoctl.domain.credentials.sessions import create_session
from thermoctl.web.shared.tokens import token_grants


def test_a_csrf_token_with_other_characters_does_not_match() -> None:
    assert check_csrf("ä", "secret", "key") is False


def test_a_secret_with_a_lone_surrogate_has_a_hash() -> None:
    assert len(hash_secret("\ud800")) == 64


def test_a_damaged_password_hash_matches_nothing() -> None:
    stored = hash_password("passwort-lang-genug")
    damaged = stored[: stored.rindex("$") + 1] + "AAAA"
    assert verify_password("passwort-lang-genug", damaged) is False


def test_a_long_user_agent_is_shortened_to_the_column(session: Session) -> None:
    entry, _secret = create_session(session, create_user(session, "a"), 60, user_agent="x" * 400)
    assert entry.user_agent == "x" * 255


def test_a_right_with_an_unreadable_room_is_refused(session: Session) -> None:
    user = user_with_permissions(session, "a", [("zone.read", None)])
    assert token_grants(session, principal_for_user(session, user), ["zone.read:abc"]) is None
