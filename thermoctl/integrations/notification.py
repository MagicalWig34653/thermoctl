"""Fail-safe delivery of fault notices to the log and webhook."""

import asyncio
import json
import logging
import ssl
import time
from dataclasses import dataclass
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener

from sqlalchemy.orm import Session, sessionmaker

from thermoctl.config import Settings
from thermoctl.db.background import run_sql
from thermoctl.db.base import utcnow
from thermoctl.db.engine import session_scope
from thermoctl.domain.fault_notice import NOTICE_KIND_TEST, FaultNotice, with_recipient
from thermoctl.domain.setting_row import read_setting

log = logging.getLogger(__name__)

class _NoRedirectHandler(HTTPRedirectHandler):
    """Refuses every redirect a webhook answers with.

    The stdlib's default `HTTPRedirectHandler` follows a redirect and carries every
    header but `Content-*` along with it -- `Authorization` included, across hosts.
    A webhook that answers with a redirect is not a case worth supporting: whoever
    controls it (or takes it over) could otherwise point thermoctl, bearer token and
    all, at any address of their choosing. See
    docs/sicherheitsdurchsicht-2026-09-02.md. Deliberately does not require
    `https` -- a webhook to an address on the operator's own network over plain
    `http` is a legitimate case (the finding names it explicitly), and the
    redirect, not the scheme, is the actual hole.
    """

    def redirect_request(
        self,
        req: Request,
        fp: object,
        code: int,
        msg: str,
        headers: object,
        newurl: str,
    ) -> Request | None:
        raise HTTPError(req.full_url, code, "Webhook-Weiterleitung abgelehnt", None, None)  # type: ignore[arg-type]


# Built once: this opener, not `urlopen`'s default one, is what makes
# `_send_webhook` refuse redirects. Tests replace this attribute to observe what
# is sent without going over the network.
_opener = build_opener(_NoRedirectHandler())


def _send_webhook(settings: Settings, notice: FaultNotice) -> int:
    """Posts the notice and returns the webhook's HTTP status code.

    Raises on any failure (a non-2xx status, a refused redirect, a timeout, an
    unreachable host) -- callers decide for themselves whether that failure is
    something to swallow (`send`, a real fault notice must never crash the caller)
    or something to report back (`send_test`, that report is the whole point).
    """
    data = json.dumps(
        {
            "schluessel": notice.key,
            "schwere": notice.severity,
            "titel": notice.title,
            "text": notice.text,
        }
    ).encode("utf-8")
    headers = {"Content-Type": "application/json"}
    if settings.notify_webhook_token is not None:
        token = settings.notify_webhook_token.get_secret_value()
        headers["Authorization"] = f"Bearer {token}"
    request = Request(  # noqa: S310 -- address is operator configuration
        settings.notify_webhook or "", data=data, headers=headers, method="POST"
    )
    with _opener.open(request, timeout=10) as response:  # noqa: S310
        return int(response.status)


def _reason(exc: Exception) -> str:
    """What the operator reads (test button and `notify_last_error`): German, with a next step.

    Fixed texts only, so neither the address, the token nor anything the far end sent can
    end up in the interface. The technical text goes to the log."""
    if isinstance(exc, HTTPError):
        if 300 <= exc.code < 400:
            return (
                f"Der Empfänger leitet weiter (Status {exc.code}). Die direkte Adresse eintragen."
            )
        return (
            f"Der Empfänger hat die Meldung abgelehnt (Status {exc.code}). "
            "Adresse und Token prüfen."
        )
    cause = exc.reason if isinstance(exc, URLError) else exc
    if isinstance(cause, TimeoutError):
        return "Der Empfänger antwortet nicht (Zeitüberschreitung). Adresse prüfen."
    if isinstance(cause, ssl.SSLCertVerificationError):
        return "Das Zertifikat des Empfängers wird nicht anerkannt. Adresse prüfen."
    return "Empfänger nicht erreichbar. Adresse prüfen."


async def _attempt_delivery(settings: Settings, notice: FaultNotice) -> tuple[bool, str | None]:
    """Logs unconditionally, then attempts the optional webhook once.

    The shared primitive behind both `send()` and `deliver()` below -- `send()` is
    the original fire-and-forget behaviour every existing caller still gets;
    `deliver()` additionally needs to know whether the attempt succeeded, to write
    that down. Returns `(True, None)` when nothing was attempted (no webhook
    configured) -- there was nothing to fail.
    """
    log.warning(
        "%s: %s",
        notice.title,
        notice.text,
        extra={"schluessel": notice.key, "schwere": notice.severity},
    )
    if settings.notify_webhook is None:
        return True, None
    try:
        await asyncio.to_thread(_send_webhook, settings, notice)
    except Exception as exc:
        log.exception(
            "Störungsmeldung konnte nicht an den Webhook gesendet werden",
            extra={"schluessel": notice.key},
        )
        return False, _reason(exc)
    return True, None


async def send(settings: Settings, notice: FaultNotice) -> None:
    """Always logs and attempts the optional webhook, without propagating errors."""
    await _attempt_delivery(settings, notice)


async def deliver(
    session_factory: sessionmaker[Session], settings: Settings, notice: FaultNotice
) -> bool:
    """Sends a notice like `send()` above, and durably records the webhook's
    delivery outcome in the `setting` row -- what the interface's delivery display
    (part two of this feature) reads.

    Meant for every notice actually leaving the service: production notices whose
    kind passed `domain.fault_notice.notice_enabled`, and the interface's own test
    notice -- deliberately callable on its own for that, since a test button has no
    shadow cycle around it to piggyback on.

    **Ordering matters and is deliberate.** The network attempt
    (`_attempt_delivery`, via `asyncio.to_thread`) runs first and to completion,
    entirely outside any transaction. Only once it is fully done does a *new*,
    short-lived `session_scope` open, purely to write down when it was tried and
    what happened -- never while the webhook call is in flight. This project has
    already paid once for the opposite order: a network call awaited from inside an
    open transaction locked the SQLite file for as long as the call took. Nothing
    here repeats that; see `tests/test_notification.py` for the test that checks
    this property directly rather than the call order in the source.

    Writes nothing when no webhook is configured at all -- there was no delivery
    attempt to report on, only the same unconditional log line `send()` also
    writes.

    Returns whether the attempt went through (`True` as well when no webhook is
    configured -- there was nothing to fail). Callers that do not care ignore it;
    the Notbetrieb dispatch (`fault_dispatch::_deliver_emergency_notice`) uses it to decide
    whether its one repeated attempt is still due.
    """

    def read_recipient() -> Settings:
        with session_scope(session_factory) as session:
            return with_recipient(session, settings)

    settings = await run_sql(read_recipient)
    ok, error = await _attempt_delivery(settings, notice)
    if settings.notify_webhook is None:
        return ok
    def record_attempt() -> None:
        with session_scope(session_factory) as session:
            setting = read_setting(session)
            if setting is not None:
                setting.notify_last_attempt_at = utcnow()
                setting.notify_last_ok = ok
                setting.notify_last_error = error

    await run_sql(record_attempt)
    return ok


# The notice a human explicitly asked for, not one control derived from a state
# change. `severity="test"` keeps it out of `FaultNotice`'s two real categories
# ("stoerung", "entwarnung") -- a receiving system that branches on `schwere`
# should not mistake this for either.
_TEST_NOTICE = FaultNotice(
    kind=NOTICE_KIND_TEST,
    key="test",
    severity="test",
    title="Testmeldung von thermoctl",
    text="Dies ist eine Testmeldung. Keine Störung liegt vor.",
)

@dataclass(frozen=True)
class WebhookTestResult:
    """What came back from a real send attempt against the configured webhook.

    Meant for display, not for logs: `error` is one of the fixed texts of `_reason`.
    """

    ok: bool
    status_code: int | None
    duration_seconds: float
    error: str | None


def _redact(text: str, settings: Settings) -> str:
    """Removes the webhook address and token from a piece of text.

    Neither is part of any message thermoctl builds itself -- this is the second line of
    defence for an `urllib` exception that echoes the request back, since that text goes
    to the log.
    """
    token = settings.notify_webhook_token
    for secret in (settings.notify_webhook, token.get_secret_value() if token else None):
        if secret:
            text = text.replace(secret, "***")
    return text


async def send_test(settings: Settings) -> WebhookTestResult:
    """Sends a marked test notice over the exact path a real fault notice takes.

    Not a second implementation of the webhook call: same request construction
    (`_send_webhook`), same redirect refusal, same timeout. Only the notice content
    differs, and what happens with the outcome -- `send` logs and swallows it,
    this reports it back so a typo in the address shows up immediately instead of
    only the next time a sensor actually fails.

    Callers are expected to have checked `settings.notify_webhook is not None`
    already (the interface hides or explains the button otherwise); called
    without one configured, this reports that plainly instead of raising.
    """
    if settings.notify_webhook is None:
        return WebhookTestResult(
            ok=False,
            status_code=None,
            duration_seconds=0.0,
            error="Keine Adresse hinterlegt.",
        )
    start = time.monotonic()
    try:
        status_code = await asyncio.to_thread(_send_webhook, settings, _TEST_NOTICE)
    except Exception as exc:  # noqa: BLE001 -- an unfamiliar failure still needs an answer
        log.warning("Testmeldung gescheitert: %s", _redact(str(exc), settings))
        return WebhookTestResult(
            ok=False,
            status_code=exc.code if isinstance(exc, HTTPError) else None,
            duration_seconds=time.monotonic() - start,
            error=_reason(exc),
        )
    return WebhookTestResult(
        ok=True,
        status_code=status_code,
        duration_seconds=time.monotonic() - start,
        error=None,
    )
