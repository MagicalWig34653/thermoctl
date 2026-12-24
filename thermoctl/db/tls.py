"""TLS options of a MariaDB address, translated for PyMySQL in one place.

PyMySQL takes `ssl_verify_identity` and `ssl_verify_cert` from the address as text and, once
one of them is present, builds its TLS settings from them alone, without the `ssl_ca` that
SQLAlchemy hands over separately. So the finished TLS context is built here, for every engine
of the process (service, migrations, Datenpunkt), when the connection is opened.
"""

import ssl
from typing import Any

from sqlalchemy import Engine, event

_YES = {"true", "1", "yes", "on"}
_NO = {"false", "0", "no", "off"}


def _flag(arguments: dict[str, Any], name: str) -> bool | None:
    if name not in arguments:
        return None
    value = str(arguments.pop(name)).lower()
    if value not in _YES | _NO:
        raise ValueError(f"{name} in der Datenbankadresse muss true oder false sein.")
    return value in _YES


def _verified_context(options: dict[str, Any], *, check_hostname: bool) -> ssl.SSLContext:
    """A context that checks the certificate, against the system's authorities without a CA."""
    context = ssl.create_default_context(cafile=options.get("ca"), capath=options.get("capath"))
    # As PyMySQL does: certificates MySQL and MariaDB create themselves fail the strict check.
    context.verify_flags &= ~ssl.VERIFY_X509_STRICT
    context.check_hostname = check_hostname
    if options.get("cert"):
        context.load_cert_chain(options["cert"], keyfile=options.get("key"))
    if options.get("cipher"):
        context.set_ciphers(options["cipher"])
    return context


@event.listens_for(Engine, "do_connect")
def _translate_tls_options(
    dialect: Any, _record: Any, _args: Any, arguments: dict[str, Any]
) -> None:
    if dialect.driver != "pymysql":
        return
    identity = _flag(arguments, "ssl_verify_identity")
    certificate = _flag(arguments, "ssl_verify_cert")
    if identity is None and certificate is None:
        return
    options = dict(arguments.get("ssl") or {})
    # An authority is given to be used, whatever else is switched off.
    if identity or certificate or options.get("ca") or options.get("capath"):
        arguments["ssl"] = _verified_context(options, check_hostname=bool(identity))
