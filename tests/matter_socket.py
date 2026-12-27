"""A real Unix socket serving scripted responses to Matter control commands."""

import json
import os
import socketserver
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread

import pytest

QR = "MT:TESTPAYLOAD"
MANUAL = "34970112332"
FORMATTED = "3497-011-2332"
FABRIC = {"index": 1, "label": "Zuhause", "vendorId": 4937, "vendorName": "Apple"}


def bridge_status(**changes: object) -> dict[str, object]:
    return {
        "ok": True, "version": 1, "online": True, "mqttConnected": True, "port": 6655,
        "zones": [], "commissioned": False, "fabrics": [],
        "window": {"open": True, "kind": "initial", "expiresAt": None},
        "pairing": {"qrPairingCode": QR, "manualPairingCode": MANUAL},
        **changes,
    }


@contextmanager
def socket_directory(tmp_path: Path) -> Iterator[Path]:
    # The bridge's storage may be a "matter-bridge" directory below the returned one.
    if len(os.fsencode(tmp_path / "matter-bridge" / "control.sock")) <= 100:
        yield tmp_path
        return
    # Keep the socket in tmp_path even when pytest's directory exceeds sun_path.
    with TemporaryDirectory(dir="/tmp") as short:
        alias = Path(short) / "d"
        alias.symlink_to(tmp_path, target_is_directory=True)
        yield alias


Reply = dict[str, object] | bytes | Callable[[], bytes]


@contextmanager
def matter_server(directory: Path, replies: dict[str, Reply]) -> Iterator[list[str]]:
    commands: list[str] = []

    class Handler(socketserver.StreamRequestHandler):
        def handle(self) -> None:
            line = self.rfile.readline(65)
            command = line.decode().removesuffix("\n")
            commands.append(command)
            reply = replies.get(command, {"ok": False, "error": "unknown_command"})
            if isinstance(reply, dict):
                reply = json.dumps(reply).encode() + b"\n"
            if callable(reply):
                reply = reply()
            try:
                self.wfile.write(reply)
            except BrokenPipeError:
                pass  # The client can time out while the test server is still waiting.

    path = directory / "control.sock"
    try:
        server = socketserver.UnixStreamServer(os.fspath(path), Handler)
    except PermissionError:
        pytest.fail("The test environment forbids binding a real Unix socket")
    with server:
        thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01})
        thread.start()
        try:
            yield commands
        finally:
            server.shutdown()
            thread.join()
            path.unlink()
