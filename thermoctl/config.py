import os
import re
from functools import lru_cache
from hashlib import sha256
from ipaddress import IPv6Address
from pathlib import Path
from typing import Literal, Self
from urllib.parse import urlsplit

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import make_url

EXTERNAL_ZIGBEE_ID_ROOT = "z2m-external/"
LOCAL_ZIGBEE_ID_ESCAPE = "z2m-local/"

# Zulässige Pfade für den MCP-Endpunkt: nur unreservierte URL-Zeichen je Segment, kein
# Leerraum, kein Prozent-Escape, keine leeren Segmente.
_MCP_PATH_RE = re.compile(r"^(/[A-Za-z0-9._~-]+)+$")

# Erste Pfadebene, die der MCP-Pfad nicht belegen darf: OAuth-Endpunkte, Wurzelpfade der
# Weboberfläche und die von FastAPI erzeugten Seiten. `tests/test_config_mcp_http.py`
# prüft diese Liste gegen die echten Routen von `create_app()` -- eine neue Weboberflächen-
# Route, die hier fehlt, lässt diesen Test scheitern.
RESERVED_MCP_PATHS: tuple[str, ...] = (
    "/authorize", "/token", "/register", "/revoke", "/oauth", "/api", "/static",
    "/.well-known", "/docs", "/redoc", "/openapi.json", "/healthz",
    "/absence", "/account", "/app", "/ui-api", "/audit", "/changes", "/control", "/controllers",
    "/device-commands",
    "/devices", "/glossar", "/groups", "/heating-time", "/interfaces", "/kiosk",
    "/kiosk-api", "/kiosk-tokens", "/login", "/logout", "/modes", "/passkey", "/passkeys", "/plant",
    "/relay-wear", "/schedule", "/settings", "/setup", "/statistics",
    "/temperature-history", "/tokens", "/users", "/vacation", "/zones",
)


class Settings(BaseSettings):
    """Settings from the environment or .env.

    This holds exclusively what is a secret or is needed before the database is
    available. Everything domain-specific comes from the `setting` table.
    """

    model_config = SettingsConfigDict(
        env_prefix="THERMOCTL_", env_file=".env", extra="ignore"
    )

    database_url: str
    secret_key: SecretStr = Field(min_length=32)
    bind_host: str = "0.0.0.0"  # noqa: S104 — intentional in the container
    bind_port: int = 8000
    gateway_health_port: int | None = Field(default=None, ge=1, le=65535)
    gateway_health_window_seconds: int = Field(default=600, ge=1)
    # A primary broker without Zigbee2MQTT can still carry HA or Matter traffic.
    gateway_health_require_local_zigbee: bool = True
    # Path prefix the interface is served under -- e.g. behind a reverse proxy that
    # publishes it below a path instead of at the domain root. The motivating case is
    # running as a Home Assistant add-on: Home Assistant's Ingress proxies the
    # interface under `/api/hassio_ingress/<random-token>/` and expects every
    # generated link, redirect, cookie and static asset to stay under that same
    # prefix. Read once at startup from configuration -- not from the request.
    #
    # This value is no longer applied to every request unconditionally (it was, up
    # to the point the add-on's port was also exposed directly to a reverse proxy --
    # see `docs/STATUS.md`). It is instead the one *trusted reference value* that
    # `thermoctl.app.create_app()`'s `resolve_root_path` middleware compares an
    # incoming request's `X-Ingress-Path` header against, request by request: the
    # prefix only applies when the header reproduces this value exactly. The header
    # itself stays untrusted input -- whoever reaches the service directly could set
    # it to anything, and trusting it unconditionally would let them steer where
    # every generated link, redirect and cookie points (an open redirect on every
    # page). Comparing it against a value this same process already learned from the
    # Supervisor at start-up (`docker/thermoctl_ingress.py`) closes that hole without
    # giving up Ingress support. See `thermoctl.app._ingress_header_prefix` for the
    # actual comparison and why it is exact, and why a request that comes in without
    # this header (or with the wrong value) is treated as "no prefix" rather than
    # trusting it or rejecting the request outright.
    # Empty means "served at the domain root", the default and by far the common case
    # (and also disables the header check above entirely -- an instance with nothing
    # configured has nothing to compare a header against and must never gain a
    # prefix from a request alone).
    root_path: str = ""
    log_level: str = "INFO"
    log_format: str = "json"
    # Connection pool for server databases (MariaDB). SQLite keeps SQLAlchemy's own
    # pool choice and ignores these.
    db_pool_size: int = Field(default=10, ge=1)
    db_max_overflow: int = Field(default=20, ge=0)
    db_pool_timeout: int = Field(default=30, ge=1)
    db_pool_recycle: int = Field(default=1800, ge=-1)
    # Background task that warns when the event loop was blocked (> 500 ms).
    loop_monitor_enabled: bool = True
    secure_cookies: bool = False
    mqtt_enabled: bool = False
    mqtt_host: str | None = None
    mqtt_port: int = 1883
    mqtt_tls: bool = False
    mqtt_username: str | None = None
    mqtt_password: SecretStr | None = None
    mqtt_client_id: str = "thermoctl"
    mqtt_base_topic: str = "zigbee2mqtt"
    # Our own subtree: this is where thermoctl publishes its state and listens for
    # commands. Kept separate from `mqtt_base_topic`, which belongs to Zigbee2MQTT --
    # two writers in one subtree would be the most reliable way to a bug nobody can
    # trace anymore.
    mqtt_prefix: str = "thermoctl"
    mqtt_ca_cert: str | None = None
    # Optional replacement for the Zigbee2MQTT source. The primary MQTT
    # connection continues to carry the thermoctl, HA and Matter topics.
    z2m_external_host: str | None = None
    z2m_external_port: int = Field(default=1883, ge=1, le=65535)
    z2m_external_tls: bool = False
    z2m_external_ca_cert: str | None = None
    z2m_external_username: str | None = None
    z2m_external_password: SecretStr | None = None
    z2m_external_password_file: Path | None = None
    z2m_external_client_id: str | None = None
    z2m_external_base_topic: str = "zigbee2mqtt"
    z2m_external_devices: tuple[str, ...] = ()
    z2m_external_allow_switching: bool = False
    fleet_zigbee_snapshot: Path | None = None

    matter_bridge: str = "off"
    matter_bridge_storage_dir: Path | None = None
    # Region-dependent: iotx-eu, iotx-us, iotx-ap. Lives in configuration and not in
    # source code for that reason (principle 1) — whoever registered their devices in
    # a different region enters theirs here instead of changing the adapter.
    meross_api_base: str = "https://iotx-eu.meross.com"
    meross_email: str | None = None
    meross_password: SecretStr | None = None
    mcp_token: SecretStr | None = None
    mcp_mode: Literal["off", "path", "port"] = "off"
    mcp_path: str = "/mcp"
    mcp_port: int | None = None
    public_url: str | None = None
    mcp_public_url: str | None = None

    @field_validator("matter_bridge_storage_dir", mode="before")
    @classmethod
    def _empty_matter_storage_dir(cls, value: object) -> object:
        return None if value == "" else value

    # --- Passkeys (WebAuthn) ---------------------------------------------------------
    # The relying party id is the bare hostname under which the interface is
    # reachable — no scheme, no port. It lives **exclusively** here and is never built
    # from the request's `Host` header: that is set by the caller, and a relying party
    # id under the caller's control would cancel out the very protection WebAuthn is
    # supposed to give.
    #
    # Without this setting, passkeys are disabled — not halfway, but entirely: the
    # login page then doesn't offer them at all.
    passkey_rp_id: str | None = None
    passkey_rp_name: str = "thermoctl"
    # The allowed origin against which the authenticator's response is checked. Left
    # empty, `https://<passkey_rp_id>` applies. For development on your own machine
    # you need `http://localhost:8000` here — WebAuthn only allows http there.
    passkey_origin: str | None = None
    notify_webhook: str | None = None
    notify_webhook_token: SecretStr | None = None

    @field_validator("z2m_external_host")
    @classmethod
    def _external_host(cls, value: str | None) -> str | None:
        if value is None or not value.strip():
            return None
        value = value.strip()
        if re.fullmatch(r"[a-zA-Z0-9._:%-]+", value) is None:
            raise ValueError("Hostnamen oder IP-Adresse ohne URL oder Zugangsdaten angeben")
        if ":" in value:
            IPv6Address(value)
        return value

    @field_validator("z2m_external_base_topic")
    @classmethod
    def _external_base_topic(cls, value: str) -> str:
        value = value.strip("/")
        if not value or any(char in value for char in ("+", "#", "\x00")):
            raise ValueError("Basis-Topic ohne MQTT-Platzhalter angeben")
        return value

    @field_validator("z2m_external_devices")
    @classmethod
    def _external_device_names(cls, values: tuple[str, ...]) -> tuple[str, ...]:
        for name in values:
            if (
                not name.strip() or len(name) > 128 or name == "bridge"
                or any(c in name for c in "/+#\x00")
            ):
                raise ValueError(
                    "Gerätenamen mit bis zu 128 Zeichen ohne '/' oder MQTT-Platzhalter angeben"
                )
        return tuple(dict.fromkeys(values))

    @model_validator(mode="after")
    def _separate_mqtt_namespaces(self) -> Self:
        if self.mqtt_enabled and self.z2m_external_host is not None:
            prefix = self.mqtt_prefix.strip("/")
            base = self.z2m_external_base_topic
            # The host can be a DNS alias of the primary broker. A shared
            # subtree can feed Zigbee state into the primary command wildcard.
            if prefix and (
                prefix == base or base.startswith(f"{prefix}/") or prefix.startswith(f"{base}/")
            ):
                raise ValueError("Externes Basis-Topic und THERMOCTL_MQTT_PREFIX überlappen")
        return self

    def external_zigbee_device_prefix(self) -> str:
        """Reserve device identities per source, independently of local Zigbee names."""
        host = (self.z2m_external_host or "").casefold()
        identity = f"{host}\0{self.z2m_external_port}\0{self.z2m_external_base_topic}"
        return f"{EXTERNAL_ZIGBEE_ID_ROOT}{sha256(identity.encode()).hexdigest()}/"

    @field_validator("root_path")
    @classmethod
    def _normalise_root_path(cls, value: str) -> str:
        """Normalises the configured prefix and rejects anything that isn't one.

        `""` and `"/"` both mean "no prefix" and collapse to `""`. Anything else must
        start with `/` (a bare path, not an absolute URL) and must not carry a
        trailing slash -- `request.scope["root_path"]` is conventionally without one,
        and FastAPI's own link generation assumes that. Also rejects a line break:
        this value can end up in log lines and, via `root_path`, in every `Location`
        header the service sends.
        """
        value = value.strip()
        if value in ("", "/"):
            return ""
        if "\n" in value or "\r" in value:
            raise ValueError("THERMOCTL_ROOT_PATH darf keine Zeilenumbrueche enthalten")
        if not value.startswith("/"):
            raise ValueError("THERMOCTL_ROOT_PATH muss mit '/' beginnen (oder leer sein)")
        return value.rstrip("/")

    def passkeys_available(self) -> bool:
        """Without a relying party id there are no passkeys — and none half-enabled."""
        return bool(self.passkey_rp_id)

    def mcp_base_url(self) -> str | None:
        """Öffentliche Ressourcenadresse für den gewählten MCP-HTTP-Modus."""
        if self.mcp_mode == "off":
            return None
        if self.mcp_mode == "port" or self.mcp_public_url is not None:
            return self.mcp_public_url
        if self.public_url is None:
            return None
        # public_url ist die öffentliche Adresse der Web-App inklusive eines eventuellen
        # Pfad-Präfixes; root_path wird hier bewusst nicht noch einmal hinzugefügt.
        return self.public_url + self.mcp_path

    def validate_mcp_http(self) -> None:
        """Verweigert einen HTTP-Start mit unvollständigen oder unsicheren Adressen."""
        if self.mcp_mode == "off":
            return
        if not self.public_url:
            raise ValueError("THERMOCTL_PUBLIC_URL ist im MCP-HTTP-Modus erforderlich")

        self._validate_public_url("THERMOCTL_PUBLIC_URL", self.public_url)
        if self.mcp_public_url is not None:
            self._validate_public_url("THERMOCTL_MCP_PUBLIC_URL", self.mcp_public_url)

        if self.mcp_mode == "port":
            if self.mcp_port is None or not 1 <= self.mcp_port <= 65535:
                raise ValueError("THERMOCTL_MCP_PORT muss zwischen 1 und 65535 liegen")
            if not self.mcp_public_url:
                raise ValueError("THERMOCTL_MCP_PUBLIC_URL ist im Modus port erforderlich")

        # Im Modus port hat der Pfad keine Bedeutung (der Dienst lauscht auf eigenem
        # Port), deshalb blockiert ein ungültiger Wert dort den Start nicht.
        if self.mcp_mode != "path":
            return
        path = self.mcp_path
        if not _MCP_PATH_RE.fullmatch(path) or any(
            segment in (".", "..") for segment in path.split("/")
        ):
            raise ValueError(
                "THERMOCTL_MCP_PATH muss ein Pfad aus Segmenten mit Buchstaben, Ziffern "
                "und . _ ~ - sein, ohne abschließenden Schrägstrich und ohne '.'/'..'"
            )

        if any(path == prefix or path.startswith(prefix + "/") for prefix in RESERVED_MCP_PATHS):
            raise ValueError("THERMOCTL_MCP_PATH kollidiert mit einem reservierten Pfad")
        if self.root_path and (
            path == self.root_path
            or path.startswith(self.root_path + "/")
            or self.root_path.startswith(path + "/")
        ):
            raise ValueError("THERMOCTL_MCP_PATH kollidiert mit THERMOCTL_ROOT_PATH")

    @staticmethod
    def _validate_public_url(name: str, value: str) -> None:
        """Prüft eine konfigurierte öffentliche Basis-URL vor ihrer Weitergabe."""
        if "\n" in value or "\r" in value:
            raise ValueError(f"{name} darf keine Zeilenumbrüche enthalten")
        if value != value.strip() or any(zeichen.isspace() for zeichen in value):
            raise ValueError(f"{name} darf keinen Leerraum enthalten")
        if not value.isascii():
            raise ValueError(f"{name} darf nur ASCII-Zeichen enthalten (Punycode für Umlaute)")
        try:
            parsed = urlsplit(value)
            hostname = parsed.hostname
            parsed.port  # noqa: B018 -- löst bei ungültigem Port ValueError aus
        except ValueError as exc:
            raise ValueError(f"{name} ist keine gültige URL") from exc
        if parsed.scheme not in ("http", "https") or not hostname:
            raise ValueError(f"{name} braucht eine vollständige HTTP(S)-URL")
        if parsed.scheme == "http" and hostname not in ("localhost", "127.0.0.1", "::1"):
            raise ValueError(f"{name} erlaubt HTTP nur für localhost oder Loopback")
        if parsed.username is not None or parsed.password is not None:
            raise ValueError(f"{name} darf keine Zugangsdaten enthalten")
        if value.endswith("/"):
            raise ValueError(f"{name} darf nicht mit '/' enden")
        if value.endswith(":"):
            raise ValueError(f"{name} hat einen leeren Port")
        if parsed.query or parsed.fragment or "?" in value or "#" in value or ";" in value:
            raise ValueError(f"{name} darf weder Query noch Fragment noch Parameter enthalten")
        # Ein Pfad ist erlaubt: hinter einem Reverse-Proxy mit Pfad-Präfix (THERMOCTL_ROOT_PATH,
        # Home-Assistant-Ingress) ist die öffentliche Adresse der Web-App `https://host/praefix`.
        if parsed.path and (
            not _MCP_PATH_RE.fullmatch(parsed.path)
            or any(segment in (".", "..") for segment in parsed.path.split("/"))
        ):
            raise ValueError(f"{name} hat einen ungültigen Pfad")

    def passkey_allowed_origin(self) -> str:
        """The origin the authenticator must have seen."""
        if self.passkey_origin:
            return self.passkey_origin.rstrip("/")
        return f"https://{self.passkey_rp_id}"

    def sanitized_database_url(self) -> str:
        """The connection string without credentials — for log output."""
        return make_url(self.database_url).render_as_string(hide_password=True)

    def sanitized_mqtt_connection(self) -> str:
        """The MQTT connection details without the password — for log output."""
        log = "mqtts" if self.mqtt_tls else "mqtt"
        user = f"{self.mqtt_username}@" if self.mqtt_username else ""
        host = self.mqtt_host or "<nicht konfiguriert>"
        return f"{log}://{user}{host}:{self.mqtt_port}"


def meross_credentials_configured(settings: Settings) -> bool:
    """Whether a Meross account is set up at all -- email **and** password.

    The single place both `services/shadow_loop.py` (whether the loop is needed) and
    `domain/interfaces.py` (whether the interfaces page may call the reconciliation
    "running") ask this question, so they cannot drift apart on what "configured"
    means. An email without a password, or the reverse, cannot sign in -- reporting
    such a half-entered account as configured would be wrong in both places. Lives
    here rather than in `integrations/meross.py` so the domain need not import the
    integration (Entflechten L3, B8).
    """
    return settings.meross_email is not None and settings.meross_password is not None


@lru_cache
def get_settings() -> Settings:
    """This process's settings.

    `THERMOCTL_ENV_FILE` selects the file -- empty means none. The test suite needs
    this: previously, the test run also read the developer's `.env`, and whoever
    entered THERMOCTL_PASSKEY_RP_ID there saw three tests turn red that had nothing to
    do with their change. The more dangerous case is the reverse -- a setting that is
    set locally and missing in CI makes tests look green that will fail there. This is
    the second attempt at the same bug; the first only set the two required variables.

    Evaluated here and not in `model_config`: an `os.environ` access there would run
    at module **import** time, i.e. before any test can set anything.
    """
    file = os.environ.get("THERMOCTL_ENV_FILE", ".env")
    return Settings(_env_file=file or None)
