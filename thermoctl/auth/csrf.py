import hashlib
import hmac

CSRF_HEADER = "X-CSRF-Token"
CSRF_FIELD_NAME = "csrf_token"

# Not httpOnly: the UI (Svelte app) needs to be able to read the value to send it as a
# header. Harmless, because the token itself does not reveal anything that could be
# used to take over the session — it is only bound to it.
CSRF_COOKIE_NAME = "thermoctl_csrf"


def csrf_token(session_secret: str, secret_key: str) -> str:
    """Bound to the session: a token from a foreign session does not match."""
    return hmac.new(
        secret_key.encode(), session_secret.encode(), hashlib.sha256
    ).hexdigest()


def check_csrf(submitted: str | None, session_secret: str, secret_key: str) -> bool:
    if not submitted:
        return False
    # As bytes: `compare_digest` refuses text with other than ASCII characters.
    expected = csrf_token(session_secret, secret_key).encode()
    return hmac.compare_digest(submitted.encode("utf-8", "replace"), expected)
