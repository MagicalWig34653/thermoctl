"""Mini-MQTT-Broker (3.1.1) mit eingebautem Zigbee2MQTT-Nachbau für Browsertests.

Nur das, was thermoctl (aiomqtt/paho) braucht: CONNECT/CONNACK, SUBSCRIBE/SUBACK mit `+`/`#`,
PUBLISH (QoS 0 und 1, kein retained), PINGREQ, DISCONNECT, mehrere Clients. Jeder Client hat
einen Thread; alle Zustände hinter einem Schloss. Kein Schlafen auf Verdacht: der Test wartet mit
`wait_for` auf Bedingungen, und die Antwort des Nachbaus wartet auf ein `Event` (`gate`).

Der z2m-Nachbau: kommt `<basis>/bridge/request/networkmap`, antwortet er auf
`<basis>/bridge/response/networkmap` -- je nach `mode` mit der Netzkarte, mit der Fehlerantwort
oder gar nicht.
"""

from __future__ import annotations

import json
import socket
import threading
import time
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any, Literal

Mode = Literal["ok", "error", "silent"]


def _topic_matches(pattern: str, topic: str) -> bool:
    want, have = pattern.split("/"), topic.split("/")
    for i, part in enumerate(want):
        if part == "#":
            return True
        if i >= len(have) or (part != "+" and part != have[i]):
            return False
    return len(want) == len(have)


def _varint(value: int) -> bytes:
    out = bytearray()
    while True:
        byte, value = value % 128, value // 128
        out.append(byte | (128 if value else 0))
        if not value:
            return bytes(out)


def _packet(first: int, body: bytes) -> bytes:
    return bytes([first]) + _varint(len(body)) + body


def _recv_exact(sock: socket.socket, count: int) -> bytes:
    data = b""
    while len(data) < count:
        chunk = sock.recv(count - len(data))
        if not chunk:
            raise ConnectionError("Gegenstelle hat geschlossen")
        data += chunk
    return data


class FakeBroker:
    def __init__(
        self, base_topic: str, ok_payload: dict[str, Any], error_payload: dict[str, Any]
    ) -> None:
        self.base_topic = base_topic
        self._ok, self._error = ok_payload, error_payload
        self.mode: Mode = "ok"
        self.gate = threading.Event()  # gesetzt: Antwort sofort; gelöscht: Antwort wartet
        self.gate.set()
        self._lock = threading.Lock()
        self._clients: list[tuple[socket.socket, list[str]]] = []
        self.published: list[tuple[str, bytes]] = []  # alles, was Clients veröffentlicht haben
        self.retained: dict[str, bytes] = {}  # was ein echter Broker aufbewahren würde
        self.client_ids: list[str] = []
        self.subscriptions: list[str] = []
        self._closed = False
        self._server = socket.create_server(("127.0.0.1", 0))
        self.port: int = self._server.getsockname()[1]
        threading.Thread(target=self._accept, daemon=True).start()

    # -- Auswertung durch den Test ---------------------------------------------------------
    @property
    def request_topic(self) -> str:
        return f"{self.base_topic}/bridge/request/networkmap"

    @property
    def response_topic(self) -> str:
        return f"{self.base_topic}/bridge/response/networkmap"

    def published_topics(self) -> list[str]:
        with self._lock:
            return [topic for topic, _ in self.published]

    def requests(self) -> list[bytes]:
        with self._lock:
            return [p for t, p in self.published if t == self.request_topic]

    def wait_for(self, condition: Callable[[], bool], timeout: float = 15.0) -> bool:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if condition():
                return True
            time.sleep(0.02)
        return condition()

    def close(self) -> None:
        self._closed = True
        self.gate.set()
        self._server.close()
        with self._lock:
            for sock, _ in self._clients:
                try:
                    sock.close()
                except OSError:
                    pass

    # -- Protokoll ---------------------------------------------------------------------------
    def _accept(self) -> None:
        while not self._closed:
            try:
                sock, _ = self._server.accept()
            except OSError:
                return
            threading.Thread(target=self._serve, args=(sock,), daemon=True).start()

    def _serve(self, sock: socket.socket) -> None:
        filters: list[str] = []
        entry = (sock, filters)
        try:
            while True:
                first = _recv_exact(sock, 1)[0]
                length, shift = 0, 0
                while True:
                    byte = _recv_exact(sock, 1)[0]
                    length |= (byte & 127) << shift
                    shift += 7
                    if not byte & 128:
                        break
                body = _recv_exact(sock, length) if length else b""
                kind = first >> 4
                if kind == 1:  # CONNECT
                    name = int.from_bytes(body[:2], "big")
                    at = 2 + name + 4  # Protokollname, Stufe, Flags, Keepalive
                    ident = body[at + 2 : at + 2 + int.from_bytes(body[at : at + 2], "big")]
                    with self._lock:
                        self.client_ids.append(ident.decode("utf-8", "replace"))
                        self._clients.append(entry)
                    sock.sendall(_packet(0x20, b"\x00\x00"))
                elif kind == 8:  # SUBSCRIBE
                    packet_id, rest, granted = body[:2], body[2:], b""
                    while rest:
                        size = int.from_bytes(rest[:2], "big")
                        topic = rest[2 : 2 + size].decode("utf-8")
                        with self._lock:
                            filters.append(topic)
                            self.subscriptions.append(topic)
                        rest, granted = rest[3 + size :], granted + b"\x00"
                    sock.sendall(_packet(0x90, packet_id + granted))
                elif kind == 3:  # PUBLISH
                    size = int.from_bytes(body[:2], "big")
                    topic = body[2 : 2 + size].decode("utf-8")
                    at = 2 + size + (2 if (first >> 1) & 3 else 0)
                    if (first >> 1) & 3:
                        sock.sendall(_packet(0x40, body[2 + size : at]))  # PUBACK
                    if first & 1:  # RETAIN: leere Nutzlast löscht den Eintrag
                        with self._lock:
                            if body[at:]:
                                self.retained[topic] = body[at:]
                            else:
                                self.retained.pop(topic, None)
                    self._on_publish(topic, body[at:])
                elif kind == 12:  # PINGREQ
                    sock.sendall(_packet(0xD0, b""))
                elif kind == 14:  # DISCONNECT
                    return
        except ConnectionError, OSError:
            return
        finally:
            with self._lock:
                if entry in self._clients:
                    self._clients.remove(entry)
            sock.close()

    def _fan_out(self, topic: str, payload: bytes) -> None:
        encoded = topic.encode("utf-8")
        message = _packet(0x30, len(encoded).to_bytes(2, "big") + encoded + payload)
        with self._lock:
            targets = [s for s, f in self._clients if any(_topic_matches(p, topic) for p in f)]
        for sock in targets:
            try:
                sock.sendall(message)
            except OSError:
                pass

    def _on_publish(self, topic: str, payload: bytes) -> None:
        with self._lock:
            self.published.append((topic, payload))
        self._fan_out(topic, payload)  # wie ein echter Broker (auch an den Absender, falls Abo)
        if topic == self.request_topic and self.mode != "silent":
            threading.Thread(target=self._answer, args=(self.mode,), daemon=True).start()

    def answer_late(self, mode: Mode = "ok") -> None:
        """Antwortet jetzt, auch nach Ablauf der Wartezeit von thermoctl (späte Karte)."""
        self._fan_out(
            self.response_topic,
            json.dumps(self._error if mode == "error" else _fresh(self._ok)).encode("utf-8"),
        )

    def _answer(self, mode: Mode) -> None:
        self.gate.wait(30)
        time.sleep(0.05)
        body = self._error if mode == "error" else _fresh(self._ok)
        self._fan_out(self.response_topic, json.dumps(body).encode("utf-8"))


def _fresh(payload: dict[str, Any]) -> dict[str, Any]:
    """Die Fixture mit „zuletzt gesehen“ kurz vor jetzt (sonst stünde dort ein Jahr alter Wert)."""
    data: dict[str, Any] = json.loads(json.dumps(payload))
    now_ms = int(datetime.now(UTC).timestamp() * 1000)
    for i, node in enumerate(data.get("data", {}).get("value", {}).get("nodes", [])):
        if node.get("lastSeen"):
            node["lastSeen"] = now_ms - (60 + 45 * i) * 1000
    return data
