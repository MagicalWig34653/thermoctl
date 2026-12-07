"""The documentation must describe what actually exists.

Reason: when asked about it, it turned out that `docs/mcp.md` named only two of nine
tools, `.env.example` did not know about a setting, and `docs/api.md` still claimed
tokens could only be issued through a Python function -- which had been wrong since
subproject 3.

A description that has fallen behind is worse than none at all: it gets believed.
These tests keep the three places where docs and code drift apart fastest honest.
They deliberately check only *completeness* -- whether the text next to it is still
correct is still something a person has to read.
"""

import re
import shutil
import subprocess
from pathlib import Path

from tests.helpers import alle_api_routen
from thermoctl.app import create_app
from thermoctl.config import Settings
from thermoctl.domain.plant_settings import LIMITS
from thermoctl.mcp import server as mcp_server

ROOT = Path(__file__).resolve().parent.parent
WRITING_AND_READING = {"GET", "POST", "PUT", "DELETE", "PATCH"}


def test_every_rest_endpoint_is_listed_in_the_documentation() -> None:
    text = (ROOT / "docs" / "api.md").read_text(encoding="utf-8")
    missing = [
        f"{method} {route.path}"
        for route in alle_api_routen(create_app())
        if route.path.startswith("/api/")
        for method in sorted(route.methods & WRITING_AND_READING)
        if f"{method} {route.path}" not in text
    ]
    assert not missing, "docs/api.md does not describe these endpoints: " + ", ".join(missing)


def test_every_mcp_tool_is_listed_in_the_documentation() -> None:
    """The documented name has to be the **registered** one.

    An assistant reads that table and calls what it says. This used to compare the
    module's function names instead, and those are not what a client calls: the tool
    registered as `override` is written `def mcp_override` and was reachable in the
    module as `override_zone`. The documentation said `override_zone`, the test found
    a function of that name, and everything looked consistent -- while every call
    built from the documentation hit a tool that does not exist.
    """
    registered: set[str] = set()

    class RecordingServer:
        def tool(self, name: str | None = None):  # type: ignore[no-untyped-def]
            def decorator(function):  # type: ignore[no-untyped-def]
                assert name is not None
                registered.add(name)
                return function

            return decorator

        def run(self, transport: str = "stdio", **kwargs: object) -> None:
            raise AssertionError("The registration guard never starts a transport")

    mcp_server._register_tools(RecordingServer(), object(), "unused")  # type: ignore[arg-type]
    assert registered, "keine Werkzeuge registriert"

    text = (ROOT / "docs" / "mcp.md").read_text(encoding="utf-8")
    documented = set(re.findall(r"\| `(\w+)\(", text))
    missing = sorted(registered - documented)
    invented = sorted(documented - registered)
    assert not missing, f"docs/mcp.md beschreibt diese MCP-Werkzeuge nicht: {missing}"
    assert not invented, f"docs/mcp.md nennt Werkzeuge, die es nicht gibt: {invented}"

    prose_count = re.search(r"^([0-9]+) Stück,", text, re.MULTILINE)
    assert prose_count, "docs/mcp.md nennt die Werkzeugzahl nicht im erwarteten Format"
    assert int(prose_count.group(1)) == len(registered), (
        "docs/mcp.md nennt im Fließtext eine falsche Werkzeugzahl: "
        f"{prose_count.group(1)} statt {len(registered)}"
    )


def test_mcp_documentation_acknowledges_writable_control_parameters() -> None:
    text = (ROOT / "docs" / "mcp.md").read_text(encoding="utf-8")
    paragraph = next(
        (
            paragraph
            for paragraph in text.split("\n\n")
            if "set_control_parameters" in paragraph and "bewusste Ausnahme" in paragraph
        ),
        "",
    )
    assert "bewusste Ausnahme" in paragraph
    assert "setzt genau einen benannten Parameter" in paragraph
    assert "Schreibende Werkzeuge für die Konfiguration" not in text


def test_readme_actuator_claim_matches_what_is_actually_wired() -> None:
    """README.md once claimed on/off decisions reach no actuator in any stage.

    That was true until ordinary actuators were wired to the control loop
    (`domain/switch_commands.py::WIRED_INTEGRATIONS`) -- after which it was quietly
    false for a whole release, discovered only by a release review that happened to
    read `services/publishing.py` next to the README. This ties the claim to the
    set that actually decides it, so the next integration added there cannot repeat
    that silently.
    """
    from thermoctl.domain import switch_commands
    from thermoctl.integrations.actuators import (
        MerossSwitch,
        Zigbee2MqttThermostat,
        Zigbee2MqttValve,
    )
    from thermoctl.services import publishing

    text = (ROOT / "README.md").read_text(encoding="utf-8")
    wired = switch_commands.WIRED_INTEGRATIONS
    if wired:
        assert "erreichen in keiner Stufe einen Aktor" not in text, (
            "README.md behauptet weiterhin, Ein/Aus-Entscheidungen erreichten "
            f"nie einen Aktor, dabei sind diese Anbindungen verdrahtet: {sorted(wired)}"
        )
        assert "noch nicht mit dem Regelkreis verdrahtet" not in text
        assert "Ein/Aus-Befehle an gewöhnliche Aktoren" in text, (
            "README.md sollte beschreiben, dass gewöhnliche Aktoren nach "
            "'scharf und neu gestartet' geschaltet werden"
        )
    else:  # pragma: no cover - not the current state, kept for symmetry
        assert "erreichen in keiner Stufe einen Aktor" in text

    assert wired == {"zigbee2mqtt", "meross"}
    assert publishing.Zigbee2MqttValve is Zigbee2MqttValve
    assert publishing.Zigbee2MqttThermostat is Zigbee2MqttThermostat
    assert publishing.MerossSwitch is MerossSwitch
    for documented_path in (
        "Zigbee2MQTT-Schalter",
        "Zigbee-Thermostatventile ohne eigene Regelung",
        "Meross-Steckdosen",
        "selbstregelnde Ventile",
    ):
        assert documented_path in text


def test_living_docs_do_not_restore_the_pre_actuator_state() -> None:
    stale_claims = (
        "Ein/Aus-Entscheidungen erreichen keinen Aktor",
        "Ein/Aus-Entscheidungen erreichen noch keinen Aktor",
        "Ein/Aus-Entscheidungen erreichen weiterhin keinen Aktor",
        "Ein/Aus-Aktoren sind noch nicht verdrahtet",
    )
    current_sections = (
        "README.md",
        "docs/self-hosting.md",
        "docs/mqtt.md",
        "docs/mcp.md",
        "docs/sicherheitsdurchsicht.md",
        "docs/roadmap.md",
    )
    stale = [
        f"{name}: {claim}"
        for name in current_sections
        for claim in stale_claims
        if claim in (ROOT / name).read_text(encoding="utf-8")
    ]
    assert not stale, "Lebende Dokumentation beschreibt den alten Aktorstand: " + ", ".join(stale)


def test_roadmap_uses_the_registered_mcp_tool_count() -> None:
    server_source = (ROOT / "thermoctl" / "mcp" / "server.py").read_text(encoding="utf-8")
    registered = set(re.findall(r'@server\.tool\(name="([^"]+)"\)', server_source))
    text = (ROOT / "docs" / "roadmap.md").read_text(encoding="utf-8")
    match = re.search(r"MCP-Server — ([0-9]+) Werkzeuge", text)
    assert match
    assert int(match.group(1)) == len(registered)


def test_security_review_names_every_outbound_connection_kind() -> None:
    from thermoctl.config import Settings
    from thermoctl.integrations.forecast import OPEN_METEO_URL

    text = (ROOT / "docs" / "sicherheitsdurchsicht.md").read_text(encoding="utf-8")
    assert OPEN_METEO_URL in (
        ROOT / "thermoctl" / "integrations" / "forecast.py"
    ).read_text(encoding="utf-8")
    assert Settings.model_fields.keys() >= {
        "mqtt_host",
        "notify_webhook",
        "meross_api_base",
        "meross_email",
        "meross_password",
    }
    for connection in ("MQTT", "Webhook", "Wetterdienst", "Meross"):
        assert connection in text
    assert "Open-Meteo" in text


def test_security_review_names_the_fixed_raw_sql_exceptions() -> None:
    engine_source = (ROOT / "thermoctl" / "db" / "engine.py").read_text(encoding="utf-8")
    schema_source = (ROOT / "thermoctl" / "db" / "schema_state.py").read_text(encoding="utf-8")
    documented = (ROOT / "docs" / "sicherheitsdurchsicht.md").read_text(encoding="utf-8")

    assert 'cursor.execute("PRAGMA foreign_keys=ON")' in engine_source
    assert 'text("SELECT version_num FROM alembic_version")' in schema_source
    assert "`PRAGMA foreign_keys=ON`" in documented
    assert "`alembic_version`" in documented
    assert "Roh-SQL oder zusammengebaute Abfragen | keine" not in documented


def test_api_documentation_does_not_claim_identical_adapter_scope() -> None:
    text = (ROOT / "docs" / "api.md").read_text(encoding="utf-8")
    assert "genau das, was in der Oberfläche möglich ist, und umgekehrt" not in text
    assert "nicht über REST" in text


def test_every_setting_is_listed_in_the_example_file() -> None:
    """`.env.example` is the only list an operator ever gets to see.

    A setting missing from it does not exist for them -- they would only ever
    find it by reading the source code.
    """
    text = (ROOT / ".env.example").read_text(encoding="utf-8")
    present = set(re.findall(r"^(?:# )?(THERMOCTL_[A-Z0-9_]+)=", text, re.MULTILINE))
    expected = {f"THERMOCTL_{name.upper()}" for name in Settings.model_fields}
    missing = sorted(expected - present)
    assert not missing, ".env.example does not know these settings: " + ", ".join(missing)


def test_every_global_default_is_named_in_the_api_documentation() -> None:
    """`assumed_relay_lifetime_operations` was added in 0.6.0 and reachable over

    `PUT /api/v1/control/defaults`, over MCP's `read_control()`, and from the settings
    page -- but the task that built it was deliberately kept away from `docs/api.md`
    and `docs/mcp.md`, which belonged to a parallel task, and nobody closed the gap
    afterwards. `docs/api.md` is the one place that lists every global default with
    its name and bounds, so this checks it directly against `LIMITS` -- the same
    dictionary the setting's own validation reads from -- instead of against a
    hand-kept list that could quietly stop matching it.
    """
    text = (ROOT / "docs" / "api.md").read_text(encoding="utf-8")
    missing = sorted(name for name in LIMITS if f"`{name}`" not in text)
    assert not missing, "docs/api.md does not name these global defaults: " + ", ".join(missing)



LIVING_DOCS = [
    "README.md",
    "docs/STATUS.md",
    "docs/api.md",
    "docs/homebridge.md",
    "docs/mcp.md",
    "docs/mqtt.md",
    "docs/regelmodule.md",
    "docs/roadmap.md",
    "docs/self-hosting.md",
    "docs/sicherheitsdurchsicht.md",
]


def test_the_living_docs_name_no_file_that_no_longer_exists() -> None:
    """A documentation that points at a renamed module sends the reader nowhere.

    Only the *living* documents are checked -- the ones that describe the system as it
    is now, not a historical or planning record that would be falsified by rewriting
    it to match today's names.

    Grew out of the English translation: half a dozen documents went on naming the
    actuator, remote-control and control-loop modules under their old German file names
    for two days after those files had been renamed.

    **The convention this rests on:** a file name in backticks claims that the file
    exists. A name that no longer does belongs in running text -- "die Aktoren hießen
    einmal anders" -- not in backticks. Otherwise a document could not report its own
    history without failing this test, which is exactly what happened the first time:
    the passage in STATUS.md describing this very repair listed the old names in
    backticks and went red.
    """
    existing = {path.name for path in ROOT.rglob("*.py") if ".venv" not in path.parts}
    existing |= {path.name for path in (ROOT / "thermoctl/web/static").glob("*.js")}

    dead: list[str] = []
    for name in LIVING_DOCS:
        text = (ROOT / name).read_text(encoding="utf-8")
        for mentioned in sorted(set(re.findall(r"`[\w/]*?(\w+\.(?:py|js))`", text))):
            if mentioned not in existing:
                dead.append(f"{name}: {mentioned}")
    assert not dead, "Dokumentation nennt Dateien, die es nicht gibt:\n  " + "\n  ".join(dead)


def test_no_tracked_file_carries_leftover_merge_conflict_markers() -> None:
    """A resolved merge leaves no markers behind -- and nothing else notices.

    Written after exactly that happened here: a merge conflicted in two files, only
    one was resolved by hand, and `git add -A` committed the markers in the other
    straight to `main`. Every test stayed green, because no test reads the changelog,
    and the next merge inherited them.

    Only tracked files, for the same reason the physical-vocabulary guard asks git:
    the working tree also holds agent reports and scratch notes that legitimately
    contain rows of `=` characters. And only the two unambiguous markers -- a lone
    `=======` is ordinary prose formatting, `<<<<<<<` is not.
    """
    listing = subprocess.run(  # noqa: S603 -- fester Befehl, kein Fremdeingang
        [shutil.which("git") or "git", "-C", str(ROOT), "ls-files", "-z"],
        capture_output=True,
        check=True,
    )
    markers = ("<<<<<<<" "<", ">>>>>>>" ">")
    guilty: list[str] = []
    for name in listing.stdout.decode("utf-8").split("\0"):
        if not name:
            continue
        path = ROOT / name
        if not path.is_file() or path == Path(__file__):
            continue
        text = path.read_text(encoding="utf-8", errors="ignore")
        if any(marker[:-1] + " " in text for marker in markers):
            guilty.append(name)
    assert not guilty, f"Konfliktmarken stehen noch in: {', '.join(guilty)}"


def test_mqtt_documentation_names_every_command_and_state_topic_of_the_contract() -> None:
    """docs/mqtt.md lists the topic tree in section 2. A topic added to
    `publication.py` (like `command/temporary_setpoint`) without a line there would
    leave the contract undocumented -- and a bridge author reading the page would never
    learn it exists. The topics are built by the production functions, with the zone id
    written the way the page writes it (`<id>`)."""
    from thermoctl.domain.mqtt_topics import command_topics, states_topics

    text = (ROOT / "docs" / "mqtt.md").read_text(encoding="utf-8")
    topics = [
        *vars(states_topics(1, "thermoctl")).values(),
        *vars(command_topics(1, "thermoctl")).values(),
    ]
    missing = [t for t in topics if t.replace("zones/1/", "zones/<id>/") not in text]
    assert not missing, "docs/mqtt.md nennt diese Topics des Vertrags nicht: " + ", ".join(missing)


def test_homebridge_documentation_topics_match_the_code() -> None:
    """docs/homebridge.md names six MQTT topics for the `mqtt-thing` accessory.

    Written for exactly the failure mode this guard exists to catch: someone renames a
    topic in `publication.py` (or its command counterpart), the tests around the topic
    builders themselves stay green because they only check internal consistency, and
    the Homebridge instructions quietly point at a topic that no longer exists. This
    builds the same topics the production code builds -- not a copy of the string --
    and requires every one of them to appear in the documentation text.
    """
    from thermoctl.domain.mqtt_topics import command_topics, states_topics

    text = (ROOT / "docs" / "homebridge.md").read_text(encoding="utf-8")
    state = states_topics(1, "thermoctl")
    command = command_topics(1, "thermoctl")
    expected = {
        "getCurrentTemperature": state.current_temperature,
        "getTargetTemperature": state.setpoint,
        "setTargetTemperature": command.setpoint,
        "getCurrentHeatingCoolingState": state.would_heat,
        "getTargetHeatingCoolingState": state.operating_mode,
        "setTargetHeatingCoolingState": command.operating_mode,
    }
    missing = [f"{key} -> {topic}" for key, topic in expected.items() if topic not in text]
    assert not missing, (
        "docs/homebridge.md nennt diese von publication.py tatsächlich gebauten "
        "Topics nicht (mehr): " + ", ".join(missing)
    )


def test_documented_screenshots_match_what_the_documentation_actually_embeds() -> None:
    """`tools/screenshots.py --doku` only writes what `View.documented*` marks.

    The other direction matters just as much: a view whose flag was forgotten never
    gets regenerated by `--doku` even after someone embeds its image in the docs, and
    a flag left set after an image was removed from the docs keeps shipping a PNG
    nobody references. This ties the two together directly instead of trusting that
    whoever changes one remembers the other.

    README.md lives at the repository root, so it references an image as
    `docs/bilder/<name>.png`; every file under `docs/*.md` references the same image
    relative to its own directory, i.e. `bilder/<name>.png` (no `docs/` prefix -- that
    would resolve to a nonexistent `docs/docs/bilder/`). Both forms are checked, each
    anchored to the directory it is actually relative to, so a typo'd path -- say a
    `docs/*.md` file that accidentally wrote the README's `docs/bilder/...` form -- would
    not be mistaken for a real reference: rendered from within `docs/`, that string
    points nowhere.
    """
    from tools.screenshot_views import VIEWS

    expected = set()
    for view in VIEWS:
        if view.documented:
            expected.add(f"{view.stem}.png")
            if view.desktop_followup:
                expected.add(f"{view.stem}-2.png")
        if view.mobile and view.documented_mobile:
            expected.add(f"{view.stem}-mobil.png")
            if view.mobile_followup:
                expected.add(f"{view.stem}-mobil-2.png")

    embedded: set[str] = set()
    readme_text = (ROOT / "README.md").read_text(encoding="utf-8")
    embedded.update(re.findall(r"docs/bilder/([\w-]+\.png)", readme_text))
    for path in sorted((ROOT / "docs").glob("*.md")):
        text = path.read_text(encoding="utf-8")
        embedded.update(re.findall(r"(?<!docs/)\bbilder/([\w-]+\.png)", text))

    missing_flag = sorted(embedded - expected)
    assert not missing_flag, (
        "In der Dokumentation eingebundene Bilder ohne passendes documented-Kennzeichen "
        "in tools/screenshot_views.py: " + ", ".join(missing_flag)
    )

    missing_embed = sorted(expected - embedded)
    assert not missing_embed, (
        "Als documented gekennzeichnete Ansichten, die in keiner Dokumentationsdatei "
        "eingebunden sind: " + ", ".join(missing_embed)
    )


def test_homebridge_documentation_operating_modes_match_the_code() -> None:
    """The `apply` functions in docs/homebridge.md hard-code thermoctl's mode codes.

    `commands.py::OPERATING_MODES` is the one place that defines which codes a
    `command/operating_mode` message may carry. If a code there ever changes, the
    JavaScript mapping tables quoted in the Homebridge instructions -- which a person
    copies verbatim into `config.json` -- would silently stop matching what the broker
    actually accepts.
    """
    from thermoctl.integrations.mqtt.commands import OPERATING_MODES

    text = (ROOT / "docs" / "homebridge.md").read_text(encoding="utf-8")
    missing = sorted(
        mode for mode in OPERATING_MODES if f"'{mode}'" not in text and f'"{mode}"' not in text
    )
    assert not missing, (
        "docs/homebridge.md nennt diese Betriebsart-Codes aus commands.py nicht: "
        + ", ".join(missing)
    )
