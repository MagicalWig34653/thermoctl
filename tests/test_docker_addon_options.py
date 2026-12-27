"""Tests for ``docker/thermoctl_optionen.py``.

This script translates a Home Assistant add-on's ``options.json`` into the
``THERMOCTL_*`` environment variables ``thermoctl.config.Settings`` reads. It
lives under ``docker/`` rather than in the package because it runs before the
application is even importable (the entrypoint calls it with a bare
``python3``, not through the installed console script) -- so it is loaded
here by file path instead of by module name.
"""

import importlib.util
import json
import shlex
import subprocess
import sys
from pathlib import Path
from types import ModuleType

import pytest

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "docker" / "thermoctl_optionen.py"


def _load_module() -> ModuleType:
    spec = importlib.util.spec_from_file_location("thermoctl_optionen", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


optionen = _load_module()


def test_empty_options_yield_the_default_sqlite_url_under_data() -> None:
    """No `database_type`-Option gesetzt -> SQLite unter /data, wie für das Add-on verlangt."""
    assert optionen.translate({}) == {"THERMOCTL_DATABASE_URL": "sqlite:////data/thermoctl.db"}


def test_explicit_sqlite_type_gives_the_same_default_url() -> None:
    options = {"database_type": "sqlite"}
    assert optionen.translate(options)["THERMOCTL_DATABASE_URL"] == "sqlite:////data/thermoctl.db"


def test_complete_mariadb_options_build_a_connection_string() -> None:
    options = {
        "database_type": "mariadb",
        "database_host": "core-mariadb",
        "database_port": 3306,
        "database_user": "thermoctl",
        "database_password": "ein geheimnis",
        "database_name": "thermoctl",
    }
    assert (
        optionen.translate(options)["THERMOCTL_DATABASE_URL"]
        == "mysql+pymysql://thermoctl:ein%20geheimnis@core-mariadb:3306/thermoctl"
    )


def test_incomplete_mariadb_options_leave_the_database_url_unset() -> None:
    """Fehlt ein Pflichtfeld (hier: database_password), gilt keine kaputte
    Verbindungszeichenfolge, sondern gar keine -- die Anwendung meldet dann ihren
    eigenen, klareren Fehler."""
    options = {
        "database_type": "mariadb",
        "database_host": "core-mariadb",
        "database_user": "thermoctl",
        "database_name": "thermoctl",
    }
    assert "THERMOCTL_DATABASE_URL" not in optionen.translate(options)


def test_mqtt_enabled_true_becomes_the_string_true() -> None:
    assert optionen.translate({"mqtt_enabled": True})["THERMOCTL_MQTT_ENABLED"] == "true"


def test_mqtt_enabled_false_becomes_the_string_false() -> None:
    """`False` ist kein leerer Wert -- er muss trotzdem übertragen werden, sonst gilt der
    Anwendungsvorgabewert, der zufällig auch False ist, aber aus dem falschen Grund."""
    assert optionen.translate({"mqtt_enabled": False})["THERMOCTL_MQTT_ENABLED"] == "false"


def test_mqtt_tls_true_becomes_the_string_true() -> None:
    assert optionen.translate({"mqtt_tls": True})["THERMOCTL_MQTT_TLS"] == "true"


def test_an_absent_option_is_not_in_the_translation() -> None:
    assert "THERMOCTL_MQTT_HOST" not in optionen.translate({})


def test_an_empty_string_option_is_not_in_the_translation() -> None:
    """Ein im Add-on-UI leer gelassenes Feld ist JSON-technisch ein leerer String, kein
    fehlender Schlüssel -- muss ebenso wenig eine THERMOCTL_*-Variable erzeugen."""
    options = {"secret_key": ""}
    assert "THERMOCTL_SECRET_KEY" not in optionen.translate(options)


def test_mqtt_client_id_passes_through() -> None:
    """Der eigentliche Anlass des Vorgängerauftrags: EMQX-Broker binden Rechte oft an
    die Client-ID, und ohne diese Option kam thermoctl an so einem Broker gar nicht
    erst durch."""
    assert (
        optionen.translate({"mqtt_client_id": "heizung-keller"})["THERMOCTL_MQTT_CLIENT_ID"]
        == "heizung-keller"
    )


def test_mqtt_base_topic_passes_through() -> None:
    assert (
        optionen.translate({"mqtt_base_topic": "zigbee2mqtt"})["THERMOCTL_MQTT_BASE_TOPIC"]
        == "zigbee2mqtt"
    )


def test_mqtt_prefix_passes_through() -> None:
    assert optionen.translate({"mqtt_prefix": "heizung"})["THERMOCTL_MQTT_PREFIX"] == "heizung"


def test_mqtt_username_passes_through() -> None:
    assert (
        optionen.translate({"mqtt_username": "thermoctl"})["THERMOCTL_MQTT_USERNAME"]
        == "thermoctl"
    )


def test_mqtt_password_passes_through() -> None:
    assert (
        optionen.translate({"mqtt_password": "geheim"})["THERMOCTL_MQTT_PASSWORD"] == "geheim"
    )


def test_mqtt_port_passes_through() -> None:
    assert optionen.translate({"mqtt_port": 8883})["THERMOCTL_MQTT_PORT"] == "8883"


def test_mqtt_ca_cert_passes_through() -> None:
    assert (
        optionen.translate({"mqtt_ca_cert": "/ssl/mqtt-ca.pem"})["THERMOCTL_MQTT_CA_CERT"]
        == "/ssl/mqtt-ca.pem"
    )


def test_log_level_passes_through() -> None:
    assert optionen.translate({"log_level": "DEBUG"})["THERMOCTL_LOG_LEVEL"] == "DEBUG"


def test_log_format_passes_through() -> None:
    assert optionen.translate({"log_format": "plain"})["THERMOCTL_LOG_FORMAT"] == "plain"


def test_secret_key_and_meross_credentials_pass_through() -> None:
    options = {
        "secret_key": "x" * 40,
        "meross_email": "person@example.org",
        "meross_password": "pw",
    }
    result = optionen.translate(options)
    assert result["THERMOCTL_SECRET_KEY"] == "x" * 40
    assert result["THERMOCTL_MEROSS_EMAIL"] == "person@example.org"
    assert result["THERMOCTL_MEROSS_PASSWORD"] == "pw"


def test_notify_options_pass_through() -> None:
    options = {"notify_webhook": "https://example.org/hook", "notify_webhook_token": "tok"}
    result = optionen.translate(options)
    assert result["THERMOCTL_NOTIFY_WEBHOOK"] == "https://example.org/hook"
    assert result["THERMOCTL_NOTIFY_WEBHOOK_TOKEN"] == "tok"


def test_mcp_token_passes_through() -> None:
    """Anlass dieses Auftrags: das MCP-Token war nur über das freie `env`-Feld
    erreichbar, obwohl es eine eigene Beschriftung im Add-on-UI verdient."""
    assert optionen.translate({"mcp_token": "ein-token"})["THERMOCTL_MCP_TOKEN"] == "ein-token"


def test_passkey_rp_id_passes_through() -> None:
    assert (
        optionen.translate({"passkey_rp_id": "heizung.example.org"})[
            "THERMOCTL_PASSKEY_RP_ID"
        ]
        == "heizung.example.org"
    )


def test_passkey_rp_name_passes_through() -> None:
    assert (
        optionen.translate({"passkey_rp_name": "Heizung Keller"})["THERMOCTL_PASSKEY_RP_NAME"]
        == "Heizung Keller"
    )


def test_passkey_origin_passes_through() -> None:
    assert (
        optionen.translate({"passkey_origin": "https://homeassistant.local:8123"})[
            "THERMOCTL_PASSKEY_ORIGIN"
        ]
        == "https://homeassistant.local:8123"
    )


_MCP_HTTP_ZUORDNUNG = {
    "mcp_mode": ("THERMOCTL_MCP_MODE", "path"),
    "mcp_path": ("THERMOCTL_MCP_PATH", "/mcp-heizung"),
    "mcp_port": ("THERMOCTL_MCP_PORT", 8001),
    "public_url": ("THERMOCTL_PUBLIC_URL", "https://heizung.example.org"),
    "mcp_public_url": ("THERMOCTL_MCP_PUBLIC_URL", "https://mcp.example.org"),
}


@pytest.mark.parametrize("feld", sorted(_MCP_HTTP_ZUORDNUNG))
def test_mcp_http_fields_map_to_their_environment_variable(feld: str) -> None:
    """Die fünf Einstellungen für MCP über HTTP sind eigene Add-on-Felder (0.14.1),
    nicht mehr nur über das freie `env`-Feld erreichbar."""
    variable, wert = _MCP_HTTP_ZUORDNUNG[feld]
    assert optionen.translate({feld: wert})[variable] == str(wert)
    assert feld in optionen.ABGEBILDETE_FELDER
    assert feld not in optionen.BEWUSST_AUSGELASSEN


@pytest.mark.parametrize("feld", sorted(_MCP_HTTP_ZUORDNUNG))
def test_mcp_http_fields_left_empty_or_absent_set_nothing(feld: str) -> None:
    variable, _ = _MCP_HTTP_ZUORDNUNG[feld]
    assert variable not in optionen.translate({feld: ""})
    assert variable not in optionen.translate({feld: None})
    assert variable not in optionen.translate({})


def test_mcp_mode_off_is_exported_so_the_add_on_states_its_default_explicitly() -> None:
    assert optionen.translate({"mcp_mode": "off"})["THERMOCTL_MCP_MODE"] == "off"


@pytest.mark.parametrize("feld", sorted(_MCP_HTTP_ZUORDNUNG))
def test_a_mcp_http_environment_variable_set_by_the_operator_wins(feld: str) -> None:
    variable, wert = _MCP_HTTP_ZUORDNUNG[feld]
    environ = {variable: "vom-betreiber-gesetzt", **_DATABASE_ALREADY_SET}
    assert optionen.exports_for({feld: wert}, environ) == []


def test_a_mcp_url_with_shell_special_characters_survives_a_round_trip() -> None:
    """Eine Adresse darf `&`, `$`, `;` und Leerzeichen enthalten (Query wird von
    thermoctl später abgewiesen, aber die Shell darf daran nicht zerbrechen)."""
    tricky = "https://h.example.org/a?b=1&c=$HOME;touch x 'y'"
    (line,) = optionen.exports_for({"public_url": tricky}, dict(_DATABASE_ALREADY_SET))
    parsed = subprocess.run(  # noqa: S602,S603 -- fester Shell-Einzeiler, kein Fremdeingang
        f"{line}; printf '%s' \"$THERMOCTL_PUBLIC_URL\"",
        shell=True,
        capture_output=True,
        text=True,
        check=True,
    )
    assert parsed.stdout == tricky


def test_meross_api_base_has_no_dedicated_option() -> None:
    """meross_api_base ist bewusst kein flaches Add-on-Feld mehr -- nur über `env`
    oder eine echte Umgebungsvariable erreichbar, siehe BEWUSST_AUSGELASSEN."""
    assert "THERMOCTL_MEROSS_API_BASE" not in optionen.translate(
        {"meross_api_base": "https://iotx-us.meross.com"}
    )


#: THERMOCTL_DATABASE_URL is always in `translate()`'s output (SQLite defaults even for
#: an empty options dict) -- tests that are not about the database mark it as
#: already-set so it does not show up as noise in the lines under test.
_DATABASE_ALREADY_SET = {"THERMOCTL_DATABASE_URL": "irrelevant-für-diesen-test"}


def test_an_environment_variable_already_set_by_the_operator_wins() -> None:
    """Kern der Vorrangregel aus dem Auftrag: eine ausdrücklich gesetzte Umgebungsvariable
    gewinnt gegen die Optionsdatei, unabhängig davon, was darin steht."""
    options = {"secret_key": "aus-der-optionsdatei"}
    environ = {"THERMOCTL_SECRET_KEY": "vom-betreiber-gesetzt", **_DATABASE_ALREADY_SET}
    assert optionen.exports_for(options, environ) == []


def test_an_unset_environment_variable_is_exported() -> None:
    options = {"secret_key": "x" * 40}
    lines = optionen.exports_for(options, dict(_DATABASE_ALREADY_SET))
    assert lines == [f"export THERMOCTL_SECRET_KEY={shlex.quote('x' * 40)}"]


def test_a_value_with_shell_special_characters_survives_a_round_trip_through_the_shell() -> None:
    """Die eigentliche Probe für das Quoting: der Wert enthält Leerzeichen, ein
    Anführungszeichen und ein Dollarzeichen -- alles, was eine naive Einbettung in
    `export NAME=$wert` zerlegen oder als Befehl ausführen würde."""
    tricky = "geheimnis mit $VAR und 'Anführungszeichen' und \"noch mehr\""
    (line,) = optionen.exports_for({"secret_key": tricky}, dict(_DATABASE_ALREADY_SET))
    parsed = subprocess.run(  # noqa: S602,S603 -- fester Shell-Einzeiler, kein Fremdeingang
        f"{line}; printf '%s' \"$THERMOCTL_SECRET_KEY\"",
        shell=True,
        capture_output=True,
        text=True,
        check=True,
    )
    assert parsed.stdout == tricky


def test_output_is_sorted_for_a_stable_and_reviewable_diff() -> None:
    options = {"secret_key": "s" * 32, "log_level": "DEBUG"}
    lines = optionen.exports_for(options, {})
    assert lines == sorted(lines)


# --- Das freie `env`-Feld ---------------------------------------------------------


def test_env_field_assignment_is_exported() -> None:
    options = {"env": "THERMOCTL_MEROSS_API_BASE=https://iotx-us.meross.com"}
    lines = optionen.exports_for(options, dict(_DATABASE_ALREADY_SET))
    assert lines == ["export THERMOCTL_MEROSS_API_BASE=https://iotx-us.meross.com"]


def test_env_field_skips_comments_and_blank_lines() -> None:
    options = {
        "env": "\n".join(
            [
                "# ein Kommentar",
                "",
                "   ",
                "THERMOCTL_LOG_LEVEL=DEBUG",
            ]
        )
    }
    lines = optionen.exports_for(options, dict(_DATABASE_ALREADY_SET))
    assert lines == ["export THERMOCTL_LOG_LEVEL=DEBUG"]


def test_env_field_tolerates_a_leading_export() -> None:
    options = {"env": "export THERMOCTL_LOG_LEVEL=DEBUG"}
    lines = optionen.exports_for(options, dict(_DATABASE_ALREADY_SET))
    assert lines == ["export THERMOCTL_LOG_LEVEL=DEBUG"]


def test_env_field_strips_surrounding_whitespace_around_name_and_value() -> None:
    options = {"env": "  THERMOCTL_LOG_LEVEL   =   DEBUG  "}
    lines = optionen.exports_for(options, dict(_DATABASE_ALREADY_SET))
    assert lines == ["export THERMOCTL_LOG_LEVEL=DEBUG"]


def test_env_field_strips_matching_surrounding_quotes() -> None:
    options = {
        "env": "\n".join(
            [
                'THERMOCTL_LOG_LEVEL="DEBUG"',
                "THERMOCTL_LOG_FORMAT='plain'",
            ]
        )
    }
    result = dict(
        line.removeprefix("export ").split("=", 1)
        for line in optionen.exports_for(options, dict(_DATABASE_ALREADY_SET))
    )
    assert result["THERMOCTL_LOG_LEVEL"] == "DEBUG"
    assert result["THERMOCTL_LOG_FORMAT"] == "plain"


def test_env_field_keeps_inner_quotes_that_do_not_wrap_the_whole_value() -> None:
    """Nur das äußerste, passende Anführungszeichenpaar faellt weg -- eines mittendrin
    bleibt stehen."""
    options = {"env": 'THERMOCTL_SECRET_KEY="a"b"'}
    (line,) = optionen.exports_for(options, dict(_DATABASE_ALREADY_SET))
    assert line == f"export THERMOCTL_SECRET_KEY={shlex.quote('a\"b')}"


def test_env_field_discards_a_line_with_an_invalid_name() -> None:
    options = {"env": "\n".join(["123NOGO=wert", "THERMOCTL_LOG_LEVEL=DEBUG"])}
    lines = optionen.exports_for(options, dict(_DATABASE_ALREADY_SET))
    assert lines == ["export THERMOCTL_LOG_LEVEL=DEBUG"]


def test_env_field_splits_only_on_the_first_equals_sign() -> None:
    options = {"env": "THERMOCTL_NOTIFY_WEBHOOK=https://example.org/hook?a=b"}
    (line,) = optionen.exports_for(options, dict(_DATABASE_ALREADY_SET))
    assert line == f"export THERMOCTL_NOTIFY_WEBHOOK={shlex.quote('https://example.org/hook?a=b')}"


def test_env_field_overrides_a_dedicated_option() -> None:
    """Reihenfolge aus dem Auftrag: `env` gilt nach den flachen Feldern und darf sie
    überschreiben."""
    options = {"log_level": "INFO", "env": "THERMOCTL_LOG_LEVEL=DEBUG"}
    lines = optionen.exports_for(options, dict(_DATABASE_ALREADY_SET))
    assert lines == ["export THERMOCTL_LOG_LEVEL=DEBUG"]


def test_a_real_environment_variable_wins_over_the_env_field() -> None:
    options = {"env": "THERMOCTL_LOG_LEVEL=DEBUG"}
    environ = {"THERMOCTL_LOG_LEVEL": "vom-betreiber-gesetzt", **_DATABASE_ALREADY_SET}
    assert optionen.exports_for(options, environ) == []


def test_a_value_from_env_survives_a_round_trip_through_a_real_shell() -> None:
    """Auch für Werte aus `env` gilt die volle Shell-Absicherung -- nicht nur für die
    dedizierten Felder."""
    options = {"env": "THERMOCTL_SECRET_KEY=geheimnis mit $VAR und 'Anführungszeichen'"}
    (line,) = optionen.exports_for(options, dict(_DATABASE_ALREADY_SET))
    parsed = subprocess.run(  # noqa: S602,S603 -- fester Shell-Einzeiler, kein Fremdeingang
        f"{line}; printf '%s' \"$THERMOCTL_SECRET_KEY\"",
        shell=True,
        capture_output=True,
        text=True,
        check=True,
    )
    assert parsed.stdout == "geheimnis mit $VAR und 'Anführungszeichen'"


def test_env_field_absent_changes_nothing() -> None:
    options = {"secret_key": "x" * 32}
    assert optionen.exports_for(options, dict(_DATABASE_ALREADY_SET)) == optionen.exports_for(
        {**options, "env": ""}, dict(_DATABASE_ALREADY_SET)
    )


def test_env_field_that_is_not_a_string_is_ignored() -> None:
    """Ein Schemafehler oder Manipulationsversuch soll nicht abstürzen."""
    options = {"secret_key": "x" * 32, "env": None}
    lines = optionen.exports_for(options, dict(_DATABASE_ALREADY_SET))
    assert lines == [f"export THERMOCTL_SECRET_KEY={shlex.quote('x' * 32)}"]


def test_parse_env_field_directly_covers_a_line_without_an_equals_sign() -> None:
    assert optionen._parse_env_field("NUR_EIN_WORT\nTHERMOCTL_LOG_LEVEL=DEBUG") == {
        "THERMOCTL_LOG_LEVEL": "DEBUG"
    }


def test_main_without_an_options_file_prints_nothing(tmp_path: Path) -> None:
    """Der Normalfall außerhalb eines Add-ons: keine Datei, kein Verhalten ändert sich."""
    missing = tmp_path / "options.json"
    result = subprocess.run(  # noqa: S603
        [sys.executable, str(SCRIPT)],
        env={"THERMOCTL_ADDON_OPTIONS_FILE": str(missing), "PATH": "/usr/bin:/bin"},
        capture_output=True,
        text=True,
        check=True,
    )
    assert result.stdout == ""
    assert result.returncode == 0


def test_main_with_an_options_file_prints_export_lines(tmp_path: Path) -> None:
    options_file = tmp_path / "options.json"
    options_file.write_text(json.dumps({"secret_key": "s" * 32, "log_level": "DEBUG"}))
    result = subprocess.run(  # noqa: S603
        [sys.executable, str(SCRIPT)],
        env={"THERMOCTL_ADDON_OPTIONS_FILE": str(options_file), "PATH": "/usr/bin:/bin"},
        capture_output=True,
        text=True,
        check=True,
    )
    assert "export THERMOCTL_SECRET_KEY=" in result.stdout
    assert "export THERMOCTL_LOG_LEVEL=DEBUG" in result.stdout


def test_main_with_an_env_field_in_the_options_file_prints_its_export_line(
    tmp_path: Path,
) -> None:
    options_file = tmp_path / "options.json"
    options_file.write_text(
        json.dumps({"secret_key": "s" * 32, "env": "THERMOCTL_MQTT_CLIENT_ID=heizung-keller"})
    )
    result = subprocess.run(  # noqa: S603
        [sys.executable, str(SCRIPT)],
        env={"THERMOCTL_ADDON_OPTIONS_FILE": str(options_file), "PATH": "/usr/bin:/bin"},
        capture_output=True,
        text=True,
        check=True,
    )
    assert "export THERMOCTL_MQTT_CLIENT_ID=heizung-keller" in result.stdout


def test_main_reports_invalid_json_on_stderr_and_fails(tmp_path: Path) -> None:
    options_file = tmp_path / "options.json"
    options_file.write_text("{ das ist kein json")
    result = subprocess.run(  # noqa: S603
        [sys.executable, str(SCRIPT)],
        env={"THERMOCTL_ADDON_OPTIONS_FILE": str(options_file), "PATH": "/usr/bin:/bin"},
        capture_output=True,
        text=True,
    )
    assert result.returncode == 1
    assert result.stdout == ""
    assert "nicht lesbar" in result.stderr


def test_main_rejects_a_json_array_as_the_options_file(tmp_path: Path) -> None:
    options_file = tmp_path / "options.json"
    options_file.write_text("[1, 2, 3]")
    result = subprocess.run(  # noqa: S603
        [sys.executable, str(SCRIPT)],
        env={"THERMOCTL_ADDON_OPTIONS_FILE": str(options_file), "PATH": "/usr/bin:/bin"},
        capture_output=True,
        text=True,
    )
    assert result.returncode == 1
    assert "kein JSON-Objekt" in result.stderr


def test_main_never_prints_a_secret_value_to_stderr_on_success(tmp_path: Path) -> None:
    """Grundsatz 2: selbst zu Debugzwecken dürfen Zugangsdaten nicht ins Log. Bei einem
    erfolgreichen Lauf bleibt stderr also leer, wie auch immer die Werte lauten -- auch
    für eine ungültige Zeile im `env`-Feld."""
    options_file = tmp_path / "options.json"
    options_file.write_text(
        json.dumps(
            {
                "mqtt_password": "s3hr-geheim",
                "env": "\n".join(
                    [
                        "123NOGO=noch-ein-geheimnis",
                        "THERMOCTL_MEROSS_PASSWORD=auch-geheim",
                    ]
                ),
            }
        )
    )
    result = subprocess.run(  # noqa: S603
        [sys.executable, str(SCRIPT)],
        env={"THERMOCTL_ADDON_OPTIONS_FILE": str(options_file), "PATH": "/usr/bin:/bin"},
        capture_output=True,
        text=True,
        check=True,
    )
    assert result.stderr == ""
    assert "s3hr-geheim" not in result.stderr
    assert "noch-ein-geheimnis" not in result.stderr
    assert "auch-geheim" not in result.stderr


def test_every_settings_field_is_translated_or_deliberately_excluded() -> None:
    """The guard against the actual bug this task fixed.

    The MQTT client id was missed not because nobody knew about it -- it was in
    `thermoctl.config.Settings` and in `.env.example` all along -- but because
    nothing compared the add-on translation against the source of truth for what
    settings exist. This closes exactly that gap: every field on `Settings` must
    show up either in `ABGEBILDETE_FELDER` (this script actually maps it) or in
    `BEWUSST_AUSGELASSEN` (mapped nowhere, on purpose, with why). A new setting
    landing in neither dict fails here before it ever reaches an operator's add-on
    configuration screen missing an option they need.

    `env` is deliberately not a `Settings` field -- it is the free-form escape
    hatch, not a dedicated mapping -- so it appears in neither dict, and this test
    does not compare against it.
    """
    from thermoctl.config import Settings

    settings_fields = set(Settings.model_fields)
    handled = set(optionen.ABGEBILDETE_FELDER)
    excluded = set(optionen.BEWUSST_AUSGELASSEN)

    overlap = handled & excluded
    assert not overlap, (
        "Felder sowohl als abgebildet als auch als bewusst ausgelassen geführt: "
        f"{sorted(overlap)}"
    )

    missing = settings_fields - handled - excluded
    assert not missing, (
        "Settings-Felder weder in ABGEBILDETE_FELDER noch in BEWUSST_AUSGELASSEN "
        f"eingetragen: {sorted(missing)}"
    )

    stale = (handled | excluded) - settings_fields
    assert not stale, (
        "ABGEBILDETE_FELDER/BEWUSST_AUSGELASSEN verweisen auf Settings-Felder, die es "
        f"nicht mehr gibt: {sorted(stale)}"
    )


def _matter_exports(options: dict, environ: dict[str, str]) -> dict[str, str]:
    return {
        key: value
        for line in optionen.exports_for(options, environ)
        for key, _, value in [shlex.split(line)[1].partition("=")]
        if key.startswith(("MATTER_BRIDGE_", "NODE_EXTRA_CA_CERTS", "THERMOCTL_MATTER_BRIDGE"))
    }


def test_matter_uses_effective_mqtt_settings_with_the_application_port_default() -> None:
    from thermoctl.config import Settings

    options = {
        "matter_bridge": True,
        "matter_port": 5541,
        "mqtt_enabled": False,
        "mqtt_host": "option.example",
        "mqtt_ca_cert": "/data/broker-ca.pem",
        "env": (
            "THERMOCTL_MQTT_ENABLED=yes\nTHERMOCTL_MQTT_TLS=on\n"
            "THERMOCTL_MQTT_HOST=env.example\nTHERMOCTL_MQTT_PREFIX=wohnung\n"
            "THERMOCTL_MQTT_USERNAME=bridge"
        ),
    }
    environ = {"THERMOCTL_MQTT_HOST": "2001:db8::1", "THERMOCTL_MQTT_PASSWORD": "test value"}
    assert _matter_exports(options, environ) == {
        "THERMOCTL_MATTER_BRIDGE": "on",
        "MATTER_BRIDGE_MQTT_URL": f"mqtts://[2001:db8::1]:{Settings.model_fields['mqtt_port'].default}",
        "MATTER_BRIDGE_TOPIC_PREFIX": "wohnung",
        "MATTER_BRIDGE_MQTT_USERNAME": "bridge",
        "MATTER_BRIDGE_MQTT_PASSWORD": "test value",
        "MATTER_BRIDGE_MATTER_PORT": "5541",
        "NODE_EXTRA_CA_CERTS": "/data/broker-ca.pem",
    }


def test_matter_switch_uses_the_same_precedence_as_mqtt() -> None:
    options = {"matter_bridge": False, "mqtt_enabled": True, "mqtt_host": "broker.example"}
    assert _matter_exports(options, {}) == {"THERMOCTL_MATTER_BRIDGE": "off"}

    options["env"] = "THERMOCTL_MATTER_BRIDGE=on"
    assert "MATTER_BRIDGE_MQTT_URL" in _matter_exports(options, {})
    assert _matter_exports(options, {"THERMOCTL_MATTER_BRIDGE": "off"}) == {}


@pytest.mark.parametrize("override", ["MATTER_BRIDGE_MQTT_URL", "MATTER_BRIDGE_MQTT_USERNAME"])
def test_matter_does_not_copy_mqtt_password_for_a_custom_broker_or_user(override: str) -> None:
    exports = _matter_exports(
        {
            "matter_bridge": True,
            "matter_port": 5541,
            "mqtt_enabled": True,
            "mqtt_host": "broker.example",
            "mqtt_port": 1884,
            "mqtt_ca_cert": "/data/broker-ca.pem",
            "mqtt_prefix": "thermoctl",
            "mqtt_username": "thermoctl",
            "mqtt_password": "test value",
            "env": "MATTER_BRIDGE_TOPIC_PREFIX=custom\nMATTER_BRIDGE_MATTER_PORT=5542",
        },
        {override: "operator value", "MATTER_BRIDGE_MATTER_PORT": "5543"},
    )
    assert exports == {
        "THERMOCTL_MATTER_BRIDGE": "on",
        "MATTER_BRIDGE_TOPIC_PREFIX": "custom",
        **({"MATTER_BRIDGE_MQTT_URL": "mqtt://broker.example:1884"}
           if override == "MATTER_BRIDGE_MQTT_USERNAME" else {}),
    }


def test_matter_keeps_operator_url_and_credentials_from_env() -> None:
    exports = _matter_exports(
        {
            "matter_bridge": True,
            "mqtt_enabled": True,
            "mqtt_host": "broker.example",
            "mqtt_username": "thermoctl",
            "mqtt_password": "test value",
            "env": "MATTER_BRIDGE_MQTT_URL=mqtt://other.example\nMATTER_BRIDGE_MQTT_USERNAME=other"
                   "\nMATTER_BRIDGE_MQTT_PASSWORD=other value",
        },
        {},
    )
    assert exports["MATTER_BRIDGE_MQTT_URL"] == "mqtt://other.example"
    assert exports["MATTER_BRIDGE_MQTT_USERNAME"] == "other"
    assert exports["MATTER_BRIDGE_MQTT_PASSWORD"] == "other value"


def test_matter_does_not_export_password_without_username() -> None:
    exports = _matter_exports(
        {"matter_bridge": True, "mqtt_enabled": True, "mqtt_host": "broker.example",
         "mqtt_password": "test value"},
        {},
    )
    assert exports["MATTER_BRIDGE_MQTT_URL"] == "mqtt://broker.example:1883"
    assert "MATTER_BRIDGE_MQTT_PASSWORD" not in exports


@pytest.mark.parametrize("options", [{"mqtt_host": "private.example"}, {"mqtt_enabled": True}])
def test_matter_warns_without_mqtt_and_does_not_log_values(
    options: dict, capsys: pytest.CaptureFixture[str],
) -> None:
    exports = _matter_exports(
        {"matter_bridge": True, "mqtt_password": "test value", **options}, {},
    )
    assert "MATTER_BRIDGE_MQTT_URL" not in exports
    assert "MATTER_BRIDGE_MQTT_PASSWORD" not in exports
    out, err = capsys.readouterr()
    assert out == ""
    assert "Matter-Bridge" in err and "MQTT" in err and "Host" in err
    assert "private.example" not in err and "test value" not in err


def test_matter_leaves_mqtt_settings_to_an_operator_config_file(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Umgebungsvariablen schlagen in der Bridge die Datei. Abgeleitete Werte würden die
    Datei des Betreibers also still aushebeln -- nur die eigene Port-Option gilt zusätzlich."""
    options = {
        "matter_bridge": True,
        "matter_port": 5541,
        "mqtt_enabled": True,
        "mqtt_host": "broker.example",
        "mqtt_prefix": "wohnung",
        "mqtt_username": "thermoctl",
        "mqtt_password": "test value",
        "env": "MATTER_BRIDGE_CONFIG=/data/bridge.json",
    }
    assert _matter_exports(options, {}) == {
        "THERMOCTL_MATTER_BRIDGE": "on",
        "MATTER_BRIDGE_CONFIG": "/data/bridge.json",
        "MATTER_BRIDGE_MATTER_PORT": "5541",
    }

    options["mqtt_enabled"] = False
    _matter_exports(options, {})
    assert capsys.readouterr().err == "", "mit eigener Datei ist thermoctls MQTT unerheblich"


def test_a_database_password_may_contain_any_character() -> None:
    from sqlalchemy import make_url

    password = "a@b:c/d%25#e?f g"
    url = optionen._database_url(
        {
            "database_type": "mariadb", "database_host": "db", "database_user": "u@x",
            "database_password": password, "database_name": "thermoctl",
        }
    )
    assert url is not None
    parsed = make_url(url)
    assert (parsed.username, parsed.password, parsed.host) == ("u@x", password, "db")
