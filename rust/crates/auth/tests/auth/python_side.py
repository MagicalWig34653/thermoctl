"""The Python side of the Rust auth tests: thermoctl's real functions, one JSON line per call.

A request is `[command, argument]`, an answer `{"ok": value}` or `{"error": [type, text]}`.
Instants travel as ISO text, naive UTC as in the database.
"""

import asyncio
import hashlib
import json
import os
import pathlib
import subprocess
import sys
import traceback
import unicodedata
from contextlib import contextmanager
from datetime import datetime, timedelta
from decimal import Decimal
from urllib.parse import urlsplit, urlunsplit

from sqlalchemy import create_engine, select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session
from starlette.requests import Request, cookie_parser
from starlette.responses import Response

from thermoctl import audit, config
from thermoctl.auth import csrf, dependencies
from thermoctl.auth import kiosk as auth_kiosk
from thermoctl.config import Settings
from thermoctl.db.base import Base, utcnow
from thermoctl.db.engine import create_engine_from_settings
from thermoctl.db.models import operations  # noqa: F401 - registers every model
from thermoctl.db.models.credential import ApiToken
from thermoctl.db.models.identity import User
from thermoctl.domain import authz, kiosk, oauth, token_presets, ui_profile
from thermoctl.domain.credentials import passwords, secrets, sessions, tokens
from thermoctl.domain.principal import Principal
from thermoctl.web import urls
from thermoctl.web.shared import login

COMMANDS = {}
ENGINES = {}


def command(function):
    COMMANDS[function.__name__] = function
    return function


def engine_for(url):
    if url not in ENGINES:
        settings = Settings(_env_file=None, database_url=url, secret_key="t" * 40)
        ENGINES[url] = create_engine_from_settings(settings)
    return ENGINES[url]


def in_session(function):
    """The command gets an open session, committed at the end, also after a refusal."""

    def run(argument):
        with Session(engine_for(argument["url"])) as session:
            try:
                return function(session, argument)
            finally:
                session.commit()

    COMMANDS[function.__name__] = run
    return function


def plain(value):
    if isinstance(value, datetime):
        return value.isoformat(sep="T")
    if isinstance(value, Decimal):
        return str(value)
    return value


def row(entry):
    if entry is None:
        return None
    return {c.name: plain(getattr(entry, c.key)) for c in entry.__mapper__.columns}


def grants(principal):
    return sorted([[c, z] for c, z in principal.grants], key=lambda g: (g[0], g[1] or 0))


def described(principal):
    return {"user_id": principal.user_id, "token_id": principal.token_id,
            "grants": grants(principal), "ui_profile": principal.ui_profile.value}


# --- databases ----------------------------------------------------------------------------------


@command
def migrate(url):
    env = {k: v for k, v in os.environ.items() if not k.startswith("THERMOCTL_")}
    env |= {"THERMOCTL_DATABASE_URL": url, "THERMOCTL_SECRET_KEY": "x" * 48}
    env["THERMOCTL_MIGRATION_LOCK_TIMEOUT_SECONDS"] = "900"
    done = subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"], env=env,
                          capture_output=True, text=True)
    if done.returncode:
        raise RuntimeError(done.stderr[-3000:])


@command
def migrations_digest(_):
    digest = hashlib.sha256()
    for file in sorted(pathlib.Path("migrations").rglob("*.py")):
        digest.update(file.read_bytes())
    return digest.hexdigest()[:16]


@command
def sql(argument):
    url, statements = argument
    engine = create_engine(url)
    rows = []
    with engine.begin() as connection:
        for statement in statements:
            result = connection.execute(text(statement))
            rows = [[plain(v) for v in r] for r in result] if result.returns_rows else []
    engine.dispose()
    return rows


@command
def dump_database(url):
    """The statements that make a copy of a MariaDB database: seconds faster than migrating."""
    engine = create_engine(url)
    statements = []
    with engine.connect() as connection:
        for (table,) in connection.exec_driver_sql("SHOW TABLES").all():
            create = connection.exec_driver_sql(f"SHOW CREATE TABLE `{table}`").one()[1]
            statements.append([create, []])
            for values in connection.exec_driver_sql(f"SELECT * FROM `{table}`").all():  # noqa: S608
                marks = ", ".join(["%s"] * len(values))
                texts = [None if v is None else str(int(v) if isinstance(v, bool) else v)
                         for v in values]
                insert = f"INSERT INTO `{table}` VALUES ({marks})"  # noqa: S608
                statements.append([insert, texts])
    engine.dispose()
    return statements


@command
def load_database(a):
    url, statements = a
    engine = create_engine(url)
    with engine.begin() as connection:
        connection.exec_driver_sql("SET foreign_key_checks = 0")
        for statement, values in statements:
            connection.exec_driver_sql(statement, tuple(values))
    engine.dispose()


@command
def drop_database(a):
    """Ends what is still connected: a transaction left open by a test would block the drop."""
    server, name = a
    for engine in ENGINES.values():
        engine.dispose()
    engine = create_engine(server)
    with engine.begin() as connection:
        for row in connection.exec_driver_sql("SHOW PROCESSLIST").all():
            if row[3] == name:
                try:
                    connection.exec_driver_sql(f"KILL {row[0]}")
                except DBAPIError:
                    pass  # already gone
        connection.exec_driver_sql(f"DROP DATABASE IF EXISTS `{name}`")
    engine.dispose()


@in_session
def rows(session, a):
    model = {m.local_table.name: m.class_ for m in Base.registry.mappers}[a["table"]]
    order = list(model.__mapper__.primary_key)
    return [row(entry) for entry in session.scalars(select(model).order_by(*order))]


# --- passwords, secrets, sessions, tokens ---------------------------------------------------------


@command
def hash_password(plaintext):
    return passwords.hash_password(plaintext)


@command
def verify_password(argument):
    return passwords.verify_password(*argument)


@command
def hash_secret(plaintext):
    return secrets.hash_secret(plaintext)


@command
def csrf_token(argument):
    return csrf.csrf_token(*argument)


@in_session
def create_session(session, a):
    entry, secret = sessions.create_session(
        session, session.get(User, a["user_id"]), a["lifetime"], a.get("user_agent"), a.get("ip"))
    return [entry.id, secret]


@in_session
def resolve_session(session, a):
    return row(sessions.resolve_session(session, a["cookie"]))


@in_session
def revoke_all_sessions(session, a):
    return sessions.revoke_all_sessions(session, a["user_id"], keep_id=a.get("keep_id"))


def valid_until(a):
    seconds = a.get("seconds")
    return None if seconds is None else utcnow() + timedelta(seconds=seconds)


@in_session
def issue_token(session, a):
    token, plaintext = tokens.issue_token(
        session, session.get(User, a["user_id"]), a["name"],
        [tuple(g) for g in a["grants"]], valid_until(a), is_kiosk=a.get("is_kiosk", False))
    return [token.id, plaintext]


@in_session
def resolve_token(session, a):
    return row(tokens.resolve_token(session, a["token"]))


@in_session
def revoke_token(session, a):
    tokens.revoke_token(session, session.get(ApiToken, a["token_id"]))


@in_session
def issue_kiosk_token(session, a):
    token, plaintext = kiosk.issue_kiosk_token(
        session, session.get(User, a["user_id"]), "k", a["zones"], control_allowed=a["control"],
        expires_at=valid_until(a))
    return [token.id, plaintext]


@in_session
def kiosk_of(session, a):
    """What the kiosk cookie check finds, and the scope it was issued for."""
    cookie = f"thermoctl_kiosk={a['token']}".encode()
    request = Request({"type": "http", "headers": [(b"cookie", cookie)]})
    token = auth_kiosk.kiosk_token_from_cookie(request, session)
    if token is None:
        return None
    zones, control = kiosk.kiosk_scope(session, token)
    return {"zones": zones, "control": control}


COMMANDS["kiosk"] = COMMANDS["kiosk_of"]


@command
def presets(held):
    return {name: [sorted(codes), sorted(map(list, token_presets.preset_grants(
        name, [tuple(g) for g in held])), key=lambda g: (g[0], g[1] or 0))]
        for name, codes in token_presets.PRESETS.items()}


# --- signing in ----------------------------------------------------------------------------------


async def no_sleep(_seconds):
    pass


login.sleep = no_sleep


@in_session
def attempt_login(session, a):
    request = Request({"type": "http", "headers": [(b"user-agent", b"ua")],
                       "client": ("192.0.2.7", 1)})
    done = asyncio.run(login.attempt_login(request, session, a["username"], a["password"]))
    return None if done is None else done[1]


@in_session
def throttle_keys(session, a):
    return [login.throttle_key(session, name) for name in a["names"]]


@command
def login_keys(_):
    found = []
    for code in range(0x110000):
        if 0xD800 <= code < 0xE000:
            continue
        char = chr(code)
        key = login.login_key(f"x{char}x")
        if unicodedata.category(char) == "Cn":
            found.append([code, None])
        elif key != f"name:x{char}x":
            found.append([code, key])
    return found


# --- OAuth ---------------------------------------------------------------------------------------


def pair_of(pair):
    return {"access": pair.access_token, "refresh": pair.refresh_token, "expires": pair.expires_in}


@in_session
def oauth_registrations(session, a):
    results = []
    for name, uris in a["cases"]:
        try:
            results.append(["ok", oauth.register_client(session, name, uris).name])
        except oauth.OAuthError as error:
            results.append([error.error, error.description])
        session.rollback()
    return results


@in_session
def oauth_start(session, a):
    client = oauth.find_client(session, a["client_id"])
    return oauth.start_request(session, client, a["uri"], a["challenge"], a["resource"], a["state"],
                               a["expected"])


@in_session
def oauth_approve(session, a):
    request = oauth.load_request(session, a["request"])
    if request is None:
        return None
    return oauth.approve(session, request, session.get(User, a["user_id"]),
                         [tuple(g) for g in a["grants"]])


@in_session
def oauth_exchange(session, a):
    return pair_of(oauth.exchange_code(session, a["client_id"], a["code"], a["verifier"],
                                       a["redirect_uri"], a["resource"], a["expected"]))


@in_session
def oauth_refresh(session, a):
    return pair_of(oauth.refresh(session, a["client_id"], a["refresh"], a["resource"],
                                 a["expected"]))


@in_session
def oauth_revoke(session, a):
    oauth.revoke(session, a["token"])


@in_session
def oauth_revoke_account(session, a):
    return oauth.revoke_account_access(session, a["user_id"])


@in_session
def oauth_purge(session, a):
    return oauth.purge_expired(session)


# --- the whole application ----------------------------------------------------------------------

APPS = {}
KEY = "k" * 40
PUBLIC = "https://heating.example"


def app_for(url, extra):
    """The real FastAPI application on this database, MCP under /mcp included."""
    from thermoctl.app import create_app

    name = (url, json.dumps(extra, sort_keys=True))
    if name not in APPS:
        with environment(THERMOCTL_ENV_FILE="", THERMOCTL_DATABASE_URL=url,
                         THERMOCTL_SECRET_KEY=KEY, THERMOCTL_MCP_MODE="path",
                         THERMOCTL_PUBLIC_URL=PUBLIC, **extra):
            APPS[name] = create_app()
    return APPS[name]


@command
def web(a):
    """One request; the answer as `[status, headers, body]`."""
    from starlette.testclient import TestClient

    extra = a.get("env", {})
    app = app_for(a["url"], extra)
    with environment(THERMOCTL_ENV_FILE="", THERMOCTL_DATABASE_URL=a["url"],
                     THERMOCTL_SECRET_KEY=KEY, THERMOCTL_MCP_MODE="path",
                     THERMOCTL_PUBLIC_URL=PUBLIC, **extra):
        client = TestClient(app, base_url=PUBLIC, follow_redirects=False,
                            raise_server_exceptions=False, client=(a.get("peer", "peer"), 1))
        body = a.get("body")
        reply = client.request(a["method"], a["path"], headers=a.get("headers", []),
                               content=None if body is None else body.encode("latin-1"))
    return [reply.status_code, [[k.lower(), v] for k, v in reply.headers.multi_items()],
            reply.text]


# --- an authenticator ---------------------------------------------------------------------------

DEVICES = {}


class Key:
    """A private key of any algorithm, called like the P-256 key of `WebAuthnDevice`."""

    def __init__(self, algorithm):
        from cryptography.hazmat.primitives.asymmetric import ec, ed25519, rsa

        self.algorithm = algorithm
        self.key = {
            -7: lambda: ec.generate_private_key(ec.SECP256R1()),
            -35: lambda: ec.generate_private_key(ec.SECP384R1()),
            -36: lambda: ec.generate_private_key(ec.SECP521R1()),
            -8: ed25519.Ed25519PrivateKey.generate,
            -257: lambda: rsa.generate_private_key(65537, 2048),
        }[algorithm]()

    def sign(self, data, _):
        from cryptography.hazmat.primitives import hashes
        from cryptography.hazmat.primitives.asymmetric import ec, padding

        if self.algorithm == -8:
            return self.key.sign(data)
        if self.algorithm == -257:
            return self.key.sign(data, padding.PKCS1v15(), hashes.SHA256())
        digest = {-7: hashes.SHA256, -35: hashes.SHA384, -36: hashes.SHA512}[self.algorithm]
        return self.key.sign(data, ec.ECDSA(digest()))

    def cose(self):
        numbers = None if self.algorithm == -8 else self.key.public_key().public_numbers()
        if self.algorithm == -8:
            return {1: 1, 3: -8, -1: 6, -2: self.key.public_key().public_bytes_raw()}
        if self.algorithm == -257:
            return {1: 3, 3: -257, -1: numbers.n.to_bytes(256, "big"), -2: b"\x01\x00\x01"}
        curve, size = {-7: (1, 32), -35: (2, 48), -36: (3, 66)}[self.algorithm]
        return {1: 2, 3: self.algorithm, -1: curve, -2: numbers.x.to_bytes(size, "big"),
                -3: numbers.y.to_bytes(size, "big")}


def device_for(name, algorithm):
    from tests.webauthn_device import WebAuthnDevice

    class Device(WebAuthnDevice):
        """`change` says what is wrong with the next answer; the signature stays valid."""

        def __init__(self):
            super().__init__()
            self._private_key = Key(algorithm)
            self.change = {}

        def _cose_key(self):
            import cbor2

            return cbor2.dumps(self._private_key.cose())

        def _client_data(self, type_, challenge, origin):
            data = {"type": type_, "challenge": challenge, "origin": origin, "crossOrigin": False}
            data |= self.change.get("client", {})
            for field in self.change.get("without", []):
                del data[field]
            return json.dumps(data, separators=(",", ":")).encode()

        def _authenticator_data(self, rp_id, *, with_credential):
            data = super()._authenticator_data(self.change.get("rp_id", rp_id),
                                               with_credential=with_credential)
            flags = data[32] & ~self.change.get("clear", 0) | self.change.get("set", 0)
            return data[:32] + bytes([flags]) + data[33:]

    if name not in DEVICES:
        DEVICES[name] = Device()
    return DEVICES[name]


@command
def device_answer(a):
    """An authenticator's answer to the options, with the changes that `change` names."""
    device = device_for(a.get("device", "d"), a.get("algorithm", -7))
    device.change = a.get("change", {})
    origin = a.get("origin", PUBLIC)
    if "rp" in a["options"]:
        answer = device.register(a["options"], origin)
    else:
        answer = device.log_in(a["options"], origin, counter=device.change.get("counter"))
    for field, value in device.change.get("answer", {}).items():
        answer[field] = value
    for field, value in device.change.get("response", {}).items():
        answer["response"][field] = value
    return answer


@in_session
def domain(session, a):
    """The administration rules themselves, below the guards of the interface."""
    from thermoctl.domain import administration

    user = session.get(User, a["user_id"])
    if a["command"] == "deactivate":
        administration.set_user_active(session, user, False, actor_id=None)
    else:
        administration.set_user_group(session, user, a["group_id"], actor_id=None)


@in_session
def setup_token(session, a):
    from thermoctl import setup

    return setup.create_setup_token(session)


@command
def timezones(extra):
    """Every name the system lists plus these, each with whether the setup would take it."""
    from zoneinfo import available_timezones

    from thermoctl import setup

    def accepted(name):
        try:
            setup._check_timezone(name)
        except setup.InvalidTimezone:
            return False
        except Exception:  # the request would fail with 500
            return None
        return True

    return [[name, accepted(name)] for name in sorted(available_timezones()) + extra]


@command
def proxy(cases):
    """uvicorn's handling of the forwarded headers: the client and scheme it leaves behind."""
    from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

    async def run(trusted, peer, headers):
        async def app(scope, receive, send):
            pass

        scope = {"type": "http", "scheme": "unchanged",
                 "client": None if peer is None else (peer, 1),
                 "headers": [(n.encode("latin-1"), v.encode("latin-1")) for n, v in headers]}
        await ProxyHeadersMiddleware(app, trusted)(scope, None, None)
        client, scheme = scope["client"], scope["scheme"]
        return [None if client is None else client[0], None if scheme == "unchanged" else scheme]

    async def every():
        return [await run(*case) for case in cases]

    return asyncio.run(every())


# --- cookies and addresses ---------------------------------------------------------------------


@command
def cookies(headers):
    result = {}
    for header in headers:
        result.update(cookie_parser(header))
    return result


@command
def cookie_headers(a):
    """The four `Set-Cookie` pairs the way the views set and delete them."""
    response = Response()
    for name, value, http_only in a["set"]:
        response.set_cookie(name, value, max_age=a["max_age"], httponly=http_only,
                            samesite="lax", secure=a["secure"], path=a["path"])
    for name in a["delete"]:
        response.delete_cookie(name, path=a["path"])
    return [v.decode("latin-1") for k, v in response.raw_headers if k == b"set-cookie"]


@command
def csrf_verdicts(cases):
    """`csrf_protection` itself, with the settings it would read."""
    results = []
    with environment(THERMOCTL_SECRET_KEY="k" * 40, THERMOCTL_DATABASE_URL="sqlite://"):
        for case in cases:
            headers = [(b"content-type", b"application/x-www-form-urlencoded")]
            if case["cookie"] is not None:
                headers.append((b"cookie", f"thermoctl_session={case['cookie']}".encode()))
            if case["header"] is not None:
                headers.append((b"x-csrf-token", case["header"].encode()))
            body = b"" if case["field"] is None else f"csrf_token={case['field']}".encode()

            async def receive(body=body):
                return {"type": "http.request", "body": body, "more_body": False}

            request = Request({"type": "http", "method": case["method"], "path": case["path"],
                               "headers": headers, "query_string": b"", "scheme": "http",
                               "server": ("testserver", 80)}, receive)
            try:
                asyncio.run(dependencies.csrf_protection(request))
                results.append("pass")
            except dependencies.StalePage as stale:
                results.append("clear" if stale.recovery else "refuse")
    return results


@contextmanager
def environment(**values):
    before = dict(os.environ)
    os.environ.update(values)
    config.get_settings.cache_clear()
    try:
        yield
    finally:
        os.environ.clear()
        os.environ.update(before)
        config.get_settings.cache_clear()


@command
def split_urls(cases):
    results = []
    for url in cases:
        try:
            parts = urlsplit(url)
            results.append([*parts, parts.hostname, parts.username is not None,
                            urlunsplit(parts._replace(query="q=1"))])
        except ValueError:
            results.append(None)
    return results


@command
def safe_returns(cases):
    return [urls.safe_return_to(value) for value in cases]


# --- permissions ----------------------------------------------------------------------------------


@command
def permission_areas(_):
    return [[title, detail, codes] for title, detail, codes in authz.PERMISSION_AREAS]


@command
def combined_profiles(cases):
    return [ui_profile.combined_profile([ui_profile.parse_profile(v) for v in values]).value
            for values in cases]


def answer(function, *arguments):
    try:
        return function(*arguments)
    except authz.Forbidden as refusal:
        return str(refusal)


def scope(value):
    if value is None or isinstance(value, str):
        return value
    return "plant" if value.zone_ids is None else sorted(value.zone_ids)


@in_session
def matrix(session, a):
    """Every principal x permission x zone, as the running service would answer it."""
    result = {}
    principals = [(f"user {u.id}", authz.principal_for_user(session, u))
                  for u in session.scalars(select(User).order_by(User.id))]
    principals += [(f"token {t.id}", authz.principal_for_token(session, t))
                   for t in session.scalars(select(ApiToken).order_by(ApiToken.id))]
    for name, principal in principals:
        checks = {}
        for code in a["codes"]:
            checks[code] = {
                "zones": [answer(authz.require, principal, code, z) for z in a["zones"]],
                "has": [authz.has_permission(principal, code, z) for z in a["zones"]],
                "visible": [z.id for z in authz.visible_zones(session, principal, code)],
                "one": [authz.visible_zone(session, principal, z, code) is not None
                        for z in a["zones"] if z is not None],
                "scope": scope(authz.permission_scope(principal, code)),
                "covers": [(s := authz.permission_scope(principal, code)) is not None
                           and s.covers(z) for z in a["zones"]],
                "require_scope": scope(answer(authz.require_scope, principal, code)),
            }
        result[name] = {"principal": described(principal), "checks": checks}
    return result


@command
def handmade_principal(a):
    principal = Principal(1, None, frozenset((c, z) for c, z in a["grants"]))
    return [authz.has_permission(principal, c, z) for c, z in a["asked"]]


@in_session
def record(session, a):
    url = a.pop("url")  # noqa: F841 - not an argument of `record`
    entry = audit.record(session, **a)
    session.flush()
    return entry.id


def main():
    # The application logs to stdout, which belongs to the answers.
    answers, sys.stdout = sys.stdout, open(os.devnull, "w", encoding="utf-8")  # noqa: SIM115
    for line in sys.stdin:
        name, argument = json.loads(line)
        try:
            reply = {"ok": COMMANDS[name](argument)}
        except Exception as error:  # noqa: BLE001 - the Rust side decides what was expected
            reply = {"error": [type(error).__name__, str(error)]}
            if os.environ.get("PYTHON_SIDE_TRACE"):
                traceback.print_exc()
        print(json.dumps(reply), file=answers, flush=True)


if __name__ == "__main__":
    main()
