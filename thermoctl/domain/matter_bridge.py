"""Status und Kopplungsverwaltung über den lokalen Matter-Control-Socket."""

import os
import re
import socket
from pathlib import Path
from time import monotonic
from typing import Annotated, Literal

from pydantic import BaseModel, Field, StringConstraints, ValidationError
from sqlalchemy.orm import Session

from thermoctl.config import Settings
from thermoctl.domain.zones import MatterZone, matter_zones

_TIMEOUT = 2.0
# Removing fabrics and opening an enhanced window (fresh PAKE verifier) can take longer
# than a status read. A change that times out on our side may still have happened.
_CHANGE_TIMEOUT = 20.0
_MAX_ERROR_TEXT = 500
_MAX_REPLY = 1024 * 1024
_MAX_START_ERROR = 64 * 1024
_PAIRING_DATA = re.compile(r"(?i:MT:)\S+|\d{4}[- ]\d{3}[- ]\d{4}|\d{8,}")

MatterState = Literal["off", "running", "starting", "stopped", "error"]
MatterPort = Annotated[int, Field(ge=1, le=65535)]


class MatterFabric(BaseModel):
    index: int
    label: str
    vendor_id: int = Field(validation_alias="vendorId")
    vendor_name: str | None = Field(validation_alias="vendorName")


class MatterWindow(BaseModel):
    open: bool
    kind: Literal["initial", "additional"] | None
    expires_at: str | None = Field(validation_alias="expiresAt")


class MatterPairing(BaseModel):
    qr_payload: str = Field(repr=False)
    manual_code: str = Field(repr=False)


class MatterEntity(BaseModel):
    """Ein Gerät, das die Bridge gerade anbietet. Unbekannte Funktionscodes einer neueren
    Bridge bleiben erhalten; die Oberfläche zeigt sie dann roh."""

    function: Annotated[str, StringConstraints(pattern=r"^[a-z][a-z_]{0,63}$")]
    zone_id: int | None = Field(validation_alias="zoneId")
    name: str


class MatterStatus(BaseModel):
    enabled: bool
    addon: bool
    state: MatterState
    port: MatterPort
    mqtt_connected: bool | None = None
    zones: list[MatterZone] = Field(default_factory=list)
    zones_outdated: bool = False
    #: None bei ausgeschalteter, nicht antwortender oder älterer Bridge.
    entities: list[MatterEntity] | None = None
    commissioned: bool | None = None
    fabrics: list[MatterFabric] | None = None
    window: MatterWindow | None = None
    pairing: MatterPairing | None = Field(default=None, repr=False)
    error: str | None = None


class _BridgePairing(BaseModel):
    qr: Annotated[str, StringConstraints(pattern=r"^MT:.+$")] = Field(
        validation_alias="qrPairingCode", repr=False,
    )
    manual: Annotated[str, StringConstraints(pattern=r"^[0-9]{11}$")] = Field(
        validation_alias="manualPairingCode", repr=False,
    )


class BridgeStatus(BaseModel):
    """Statuszeile der Bridge, auch als Antwort auf schreibende Kommandos."""

    ok: Literal[True]
    version: Literal[1]
    online: bool
    mqtt_connected: bool = Field(validation_alias="mqttConnected")
    port: MatterPort
    zones: list[MatterZone]
    commissioned: bool
    fabrics: list[MatterFabric]
    window: MatterWindow
    pairing: _BridgePairing | None = Field(repr=False)
    entities: list[MatterEntity] | None = None


class _BridgeFailure(BaseModel):
    ok: Literal[False]
    error: Annotated[str, StringConstraints(pattern=r"^[a-z][a-z_]{0,63}$")]


class _StartError(BaseModel):
    message: str


class BridgeUnreachable(Exception):
    """Die Bridge ist aus oder der Socket antwortet nicht."""


class BridgeTimeout(BridgeUnreachable):
    """Das Kommando ist abgeschickt, die Antwort kam nicht rechtzeitig. Es kann trotzdem
    ausgeführt worden sein -- das Ergebnis ist unbekannt, nicht "nicht erreichbar"."""


class BridgeCommandError(Exception):
    """Das Kommando wurde mit einem Fehler oder einer ungültigen Antwort quittiert."""

    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


type ResetResult = BridgeStatus


def _storage_dir(settings: Settings) -> Path:
    if settings.matter_bridge_storage_dir is not None:
        return settings.matter_bridge_storage_dir
    storage = os.environ.get("MATTER_BRIDGE_STORAGE_DIR")
    if storage:
        return Path(storage)
    return Path(os.environ.get("THERMOCTL_DATA_DIR") or "/data") / "matter-bridge"


def _port_from_env() -> int | None:
    value = os.environ.get("MATTER_BRIDGE_MATTER_PORT", "")
    if re.fullmatch(r"[0-9]+", value):
        digits = value.lstrip("0")
        if 1 <= len(digits) <= 5 and int(digits) <= 65535:
            return int(digits)
    return None


def port_source() -> str:
    return "Umgebung" if _port_from_env() is not None else "Standard"


def _remaining(deadline: float) -> float:
    remaining = deadline - monotonic()
    if remaining <= 0:  # pragma: no cover - scheduling delay between socket operations
        raise TimeoutError
    return remaining


def _read_line(path: Path, command: str, timeout: float) -> bytes:
    deadline = monotonic() + timeout
    response = bytearray()
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
        client.settimeout(_TIMEOUT)
        client.connect(os.fspath(path))
        client.settimeout(_remaining(deadline))
        client.sendall(command.encode("ascii") + b"\n")
        while True:
            try:
                client.settimeout(_remaining(deadline))
                chunk = client.recv(min(4096, _MAX_REPLY + 1 - len(response)))
            except TimeoutError:
                raise BridgeTimeout from None
            if not chunk:
                break
            response.extend(chunk)
            if len(response) > _MAX_REPLY:
                raise ValueError
    if not response.endswith(b"\n") or response.count(b"\n") != 1:
        raise ValueError
    return bytes(response)


def _command(
    settings: Settings, command: str, failed_code: str, timeout: float = _TIMEOUT
) -> BridgeStatus:
    if settings.matter_bridge != "on":
        raise BridgeUnreachable
    try:
        reply = _read_line(_storage_dir(settings) / "control.sock", command, timeout)
    except BridgeTimeout:
        raise
    except OSError:
        raise BridgeUnreachable from None
    except ValueError:
        raise BridgeCommandError(failed_code) from None
    try:
        return BridgeStatus.model_validate_json(reply, strict=True)
    except ValidationError:
        # Validation errors can include raw input. Only return a protocol error code.
        try:
            failure = _BridgeFailure.model_validate_json(reply, strict=True)
        except ValidationError:
            raise BridgeCommandError(failed_code) from None
        raise BridgeCommandError(failure.error) from None


def _start_error(directory: Path) -> str | None:
    try:
        with (directory / "last-error.json").open("rb") as error_file:
            data = error_file.read(_MAX_START_ERROR + 1)
        if len(data) <= _MAX_START_ERROR:
            message = _StartError.model_validate_json(data, strict=True).message
            return _redact_pairing(message)[:_MAX_ERROR_TEXT]
    except (OSError, ValidationError):
        pass
    return None


def _redact_pairing(text: str) -> str:
    """Entfernt Kopplungsdaten aus Diagnose- und Audit-Texten."""
    return _PAIRING_DATA.sub("***", text)


def _zones_derived(addon: bool) -> bool:
    """Nur das Add-on leitet die Bridge-Zonen beim Start aus der Datenbank ab
    (`docker/entrypoint.sh`). Gibt der Betreiber sie selbst vor, bringt ein Neustart sie nie
    in Einklang -- dann gibt es keinen Hinweis."""
    return addon and not {"MATTER_BRIDGE_ZONES", "MATTER_BRIDGE_CONFIG"} & os.environ.keys()


def status(
    settings: Settings, session: Session, *, snapshot: BridgeStatus | None = None,
) -> MatterStatus:
    enabled = settings.matter_bridge == "on"
    addon = os.environ.get("THERMOCTL_ENTRYPOINT_ADDON") == "1"
    if not enabled:
        return MatterStatus(enabled=False, addon=addon, state="off", port=_port_from_env() or 5540)
    if snapshot is None:
        try:
            snapshot = _command(settings, "status", "status_failed")
        except (BridgeUnreachable, BridgeCommandError):
            error = _start_error(_storage_dir(settings))
            return MatterStatus(
                enabled=True, addon=addon, state="stopped" if error is None else "error",
                port=_port_from_env() or 5540, error=error,
            )

    pairing = None
    if snapshot.window.open and snapshot.pairing is not None:
        manual = snapshot.pairing.manual
        pairing = MatterPairing(
            qr_payload=snapshot.pairing.qr, manual_code=f"{manual[:4]}-{manual[4:7]}-{manual[7:]}",
        )
    return MatterStatus(
        enabled=True, addon=addon, state="running" if snapshot.online else "starting",
        port=snapshot.port, mqtt_connected=snapshot.mqtt_connected, zones=snapshot.zones,
        zones_outdated=_zones_derived(addon)
        and sorted(snapshot.zones, key=lambda zone: (zone["id"], zone["name"]))
        != matter_zones(session),
        commissioned=snapshot.commissioned, fabrics=snapshot.fabrics, window=snapshot.window,
        pairing=pairing, entities=snapshot.entities,
    )


def reset_pairing(settings: Settings) -> ResetResult:
    return _command(settings, "reset-pairing", "reset_failed", _CHANGE_TIMEOUT)


def set_window(settings: Settings, open_window: bool) -> BridgeStatus:
    command = "open-window" if open_window else "close-window"
    return _command(settings, command, "window_failed", _CHANGE_TIMEOUT)


def remove_fabric(settings: Settings, index: int) -> tuple[BridgeStatus, str | None]:
    command = f"remove-fabric {index}"
    if len(command) >= 64:
        raise BridgeCommandError("unknown_fabric")
    # The removal response omits the fabric. Read its vendor before sending the command.
    vendor = None
    try:
        before = _command(settings, "status", "status_failed")
    except BridgeCommandError:
        pass
    else:
        fabric = next((item for item in before.fabrics if item.index == index), None)
        if fabric is not None and fabric.vendor_name is not None:
            vendor = _redact_pairing(fabric.vendor_name)
    result = _command(settings, command, "remove_failed", _CHANGE_TIMEOUT)
    return result, vendor
