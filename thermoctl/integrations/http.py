"""Outgoing HTTP requests that stay at the address they were meant for."""

from http.client import HTTPResponse
from typing import cast
from urllib.error import HTTPError
from urllib.request import HTTPRedirectHandler, Request, build_opener


class NoRedirectHandler(HTTPRedirectHandler):
    """Refuses every redirect.

    The stdlib's default `HTTPRedirectHandler` follows a redirect and carries every
    header but `Content-*` along with it -- `Authorization` included, across hosts.
    None of the services thermoctl calls needs one. Deliberately does not require
    `https` -- an address on the operator's own network over plain `http` is a
    legitimate case.
    """

    def redirect_request(
        self, req: Request, fp: object, code: int, msg: str, headers: object, newurl: str,
    ) -> Request | None:
        raise HTTPError(req.full_url, code, "Weiterleitung abgelehnt", None, None)  # type: ignore[arg-type]


_opener = build_opener(NoRedirectHandler())


def open_url(call: str | Request, timeout: float) -> HTTPResponse:
    """`urlopen` without following redirects; raises `HTTPError` for one."""
    return cast(HTTPResponse, _opener.open(call, timeout=timeout))
