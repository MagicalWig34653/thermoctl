"""TLS options of a MariaDB address mean the same for every connection of the service."""

import ssl
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import create_engine

import thermoctl.db  # noqa: F401 -- installs the translation

ADDRESS = "mysql+pymysql://u:p@db.example.invalid/x"


class _Stop(Exception):
    pass


def _connect_arguments(monkeypatch: pytest.MonkeyPatch, query: str) -> dict[str, Any]:
    seen: dict[str, Any] = {}

    def connect(*_args: Any, **arguments: Any) -> None:
        seen.update(arguments)
        raise _Stop

    engine = create_engine(f"{ADDRESS}{query}")
    monkeypatch.setattr(engine.dialect, "connect", connect)
    with pytest.raises(_Stop):
        engine.connect()
    return seen


@pytest.fixture
def ca_file(tmp_path: Path) -> Path:
    system = ssl.create_default_context().get_ca_certs(binary_form=True)
    if not system:
        pytest.skip("no system certificate at hand")
    path = tmp_path / "ca.pem"
    path.write_text(ssl.DER_cert_to_PEM_cert(system[0]))
    return path


@pytest.mark.parametrize("option", ["ssl_verify_identity", "ssl_verify_cert"])
def test_verification_is_carried_out_with_the_given_authority(
    monkeypatch: pytest.MonkeyPatch, ca_file: Path, option: str
) -> None:
    context = _connect_arguments(monkeypatch, f"?ssl_ca={ca_file}&{option}=true")["ssl"]
    assert context.verify_mode == ssl.CERT_REQUIRED
    assert context.check_hostname is (option == "ssl_verify_identity")
    assert len(context.get_ca_certs()) == 1


def test_verification_without_an_authority_uses_those_of_the_system(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    arguments = _connect_arguments(monkeypatch, "?ssl_verify_identity=true")
    assert arguments["ssl"].verify_mode == ssl.CERT_REQUIRED
    assert arguments["ssl"].check_hostname is True
    assert "ssl_verify_identity" not in arguments


def test_switching_the_name_check_off_keeps_the_authority(
    monkeypatch: pytest.MonkeyPatch, ca_file: Path
) -> None:
    context = _connect_arguments(monkeypatch, f"?ssl_ca={ca_file}&ssl_verify_identity=false")["ssl"]
    assert context.verify_mode == ssl.CERT_REQUIRED
    assert context.check_hostname is False


def test_an_unreadable_value_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(ValueError, match="ssl_verify_identity"):
        _connect_arguments(monkeypatch, "?ssl_verify_identity=perhaps")


def test_an_address_without_these_options_stays_as_it_is(monkeypatch: pytest.MonkeyPatch) -> None:
    assert "ssl" not in _connect_arguments(monkeypatch, "")


def test_a_client_certificate_and_a_cipher_list_are_passed_on(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    loaded: list[tuple[str, str | None]] = []
    ciphers: list[str] = []
    monkeypatch.setattr(
        ssl.SSLContext, "load_cert_chain",
        lambda self, cert, keyfile=None: loaded.append((cert, keyfile)),
    )
    monkeypatch.setattr(ssl.SSLContext, "set_ciphers", lambda self, c: ciphers.append(c))

    _connect_arguments(
        monkeypatch,
        "?ssl_verify_identity=true&ssl_cert=c.pem&ssl_key=k.pem&ssl_cipher=HIGH",
    )

    assert ("c.pem", "k.pem") in loaded
    assert "HIGH" in ciphers
