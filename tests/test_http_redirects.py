"""Requests to outside services stay at the configured address."""

import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.error import HTTPError

import pytest

from thermoctl.integrations.forecast import UrllibWeatherTransport
from thermoctl.integrations.meross import UrllibJsonTransport


@pytest.fixture
def server() -> Iterator[tuple[str, list[str]]]:
    seen: list[str] = []

    class Handler(BaseHTTPRequestHandler):
        def _answer(self) -> None:
            seen.append(self.path)
            self.send_response(302 if self.path == "/start" else 200)
            self.send_header("Location", "/elsewhere")
            self.send_header("Content-Length", "2")
            self.end_headers()
            self.wfile.write(b"{}")

        do_GET = do_POST = _answer  # noqa: N815

        def log_message(self, *_args: object) -> None:
            return None

    http = HTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=http.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{http.server_port}/start", seen
    http.shutdown()
    http.server_close()


@pytest.mark.anyio
async def test_the_forecast_is_not_fetched_from_another_address(
    server: tuple[str, list[str]],
) -> None:
    url, seen = server
    with pytest.raises(HTTPError):
        await UrllibWeatherTransport().get(url)
    assert seen == ["/start"]


@pytest.mark.anyio
async def test_the_meross_request_is_not_sent_to_another_address(
    server: tuple[str, list[str]],
) -> None:
    url, seen = server
    with pytest.raises(HTTPError):
        await UrllibJsonTransport().post_json(url, {}, {})
    assert seen == ["/start"]
