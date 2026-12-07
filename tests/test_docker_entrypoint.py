"""Shell-level tests for ``docker/entrypoint.sh``.

Runs the real script with fake `alembic`/`thermoctl`/`python3` executables put
first on PATH, so this exercises exactly what the container does at start-up
without needing a real database or the installed package. The fake `thermoctl`
just dumps its environment, which is how the tests observe what the options
file turned into.
"""

import contextlib
import json
import os
import resource
import signal
import stat
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
ENTRYPOINT = ROOT / "docker" / "entrypoint.sh"
OPTIONEN_SKRIPT = ROOT / "docker" / "thermoctl_optionen.py"
INGRESS_SKRIPT = ROOT / "docker" / "thermoctl_ingress.py"


def _make_executable(path: Path, content: str) -> None:
    path.write_text(content)
    path.chmod(path.stat().st_mode | stat.S_IEXEC | stat.S_IXGRP | stat.S_IXOTH)


def _fake_bin(tmp_path: Path) -> Path:
    """A PATH directory with stand-ins for everything the entrypoint calls.

    `alembic` and `python3` (which the entrypoint invokes as bare names) plus
    `thermoctl`, standing in for the real console script the entrypoint
    ultimately `exec`s. `thermoctl` prints every `THERMOCTL_*` variable it
    sees so the test can check what the options translation produced.

    Also stand-ins for the privilege-drop machinery (`id`, `chown`, `setpriv`),
    used only by the tests that simulate a root start -- see
    ``THERMOCTL_TEST_ALS_ROOT`` and ``THERMOCTL_TEST_AUFRUFPROTOKOLL`` below.
    Every other test leaves both unset, so `id -u` falls through to the real
    binary (the test process's own, non-root uid) and `chown`/`setpriv` are
    never reached -- entrypoint.sh's root branch only runs when `id -u` is `0`.
    """
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    _make_executable(bin_dir / "alembic", "#!/bin/sh\nexit 0\n")
    _make_executable(
        bin_dir / "thermoctl",
        '#!/bin/sh\nenv | grep "^THERMOCTL_" | sort\n',
    )
    # sys.executable's path can contain spaces (this repo sits under a directory with
    # one), so it must be quoted -- an unquoted `exec` here fails with a confusing
    # "No such file or directory" for a path prefix, not the whole path. Logs each
    # invocation (script path only, never argv beyond that -- no values) so a test can
    # check the options script does not run twice, e.g. once as root and once, doomed to
    # fail, again after the privilege drop.
    _make_executable(
        bin_dir / "python3",
        "#!/bin/sh\n"
        'if [ -n "$THERMOCTL_TEST_AUFRUFPROTOKOLL" ]; then\n'
        '    echo "python3 $1" >> "$THERMOCTL_TEST_AUFRUFPROTOKOLL"\n'
        "fi\n"
        f'exec "{sys.executable}" "$@"\n',
    )
    _make_executable(
        bin_dir / "id",
        "#!/bin/sh\n"
        'if [ "$1" = "-u" ] && [ -n "$THERMOCTL_TEST_ALS_ROOT" ]; then\n'
        "    echo 0\n"
        "else\n"
        '    exec /usr/bin/id "$@"\n'
        "fi\n",
    )
    _make_executable(
        bin_dir / "chown",
        "#!/bin/sh\n"
        'if [ -n "$THERMOCTL_TEST_AUFRUFPROTOKOLL" ]; then\n'
        '    echo "chown $*" >> "$THERMOCTL_TEST_AUFRUFPROTOKOLL"\n'
        "fi\n",
    )
    _make_executable(
        bin_dir / "setpriv",
        "#!/bin/sh\n"
        'if [ -n "$THERMOCTL_TEST_AUFRUFPROTOKOLL" ]; then\n'
        '    echo "setpriv $*" >> "$THERMOCTL_TEST_AUFRUFPROTOKOLL"\n'
        "fi\n"
        "while [ $# -gt 0 ]; do\n"
        '    case "$1" in\n'
        "        --reuid=*|--regid=*|--init-groups) shift ;;\n"
        "        *) break ;;\n"
        "    esac\n"
        "done\n"
        'exec sh "$@"\n',
    )
    return bin_dir


def _run_entrypoint(tmp_path: Path, extra_env: dict[str, str]) -> subprocess.CompletedProcess:
    bin_dir = _fake_bin(tmp_path)
    env = {
        "PATH": f"{bin_dir}:/usr/bin:/bin",
        "THERMOCTL_ADDON_OPTIONS_SCRIPT": str(OPTIONEN_SKRIPT),
        "THERMOCTL_INGRESS_SCRIPT": str(INGRESS_SKRIPT),
        **extra_env,
    }
    return subprocess.run(  # noqa: S603
        ["/bin/sh", str(ENTRYPOINT)],
        env=env,
        capture_output=True,
        text=True,
    )


def test_without_an_options_file_nothing_changes(tmp_path: Path) -> None:
    """Der gewöhnliche docker-compose-Betrieb: kein /data/options.json, also keine
    Uebersetzung -- die Umgebungsvariablen, die schon gesetzt sind, kommen unverändert
    beim Anwendungsprozess an."""
    missing = tmp_path / "options.json"
    result = _run_entrypoint(
        tmp_path,
        {
            "THERMOCTL_ADDON_OPTIONS_FILE": str(missing),
            "THERMOCTL_DATABASE_URL": "sqlite:///./eigene.db",
            "THERMOCTL_SECRET_KEY": "x" * 32,
        },
    )
    assert result.returncode == 0, result.stderr
    assert "THERMOCTL_DATABASE_URL=sqlite:///./eigene.db" in result.stdout
    assert "THERMOCTL_SECRET_KEY=" + "x" * 32 in result.stdout


def test_options_file_is_translated_into_environment_variables(tmp_path: Path) -> None:
    options_file = tmp_path / "options.json"
    options_file.write_text(
        json.dumps({"secret_key": "y" * 40, "log_level": "DEBUG", "mqtt_enabled": True})
    )
    result = _run_entrypoint(tmp_path, {"THERMOCTL_ADDON_OPTIONS_FILE": str(options_file)})
    assert result.returncode == 0, result.stderr
    assert "THERMOCTL_SECRET_KEY=" + "y" * 40 in result.stdout
    assert "THERMOCTL_LOG_LEVEL=DEBUG" in result.stdout
    assert "THERMOCTL_MQTT_ENABLED=true" in result.stdout


def test_an_operator_set_variable_wins_over_the_options_file(tmp_path: Path) -> None:
    options_file = tmp_path / "options.json"
    options_file.write_text(json.dumps({"secret_key": "aus-der-datei-die-nicht-gewinnt"}))
    result = _run_entrypoint(
        tmp_path,
        {
            "THERMOCTL_ADDON_OPTIONS_FILE": str(options_file),
            "THERMOCTL_SECRET_KEY": "vom-betreiber-gesetzt",
        },
    )
    assert result.returncode == 0, result.stderr
    assert "THERMOCTL_SECRET_KEY=vom-betreiber-gesetzt" in result.stdout
    assert "aus-der-datei-die-nicht-gewinnt" not in result.stdout


def test_a_value_with_shell_special_characters_arrives_intact(tmp_path: Path) -> None:
    tricky = "geheimnis mit $VAR und 'Anführungszeichen'"
    options_file = tmp_path / "options.json"
    options_file.write_text(json.dumps({"secret_key": tricky}))
    result = _run_entrypoint(tmp_path, {"THERMOCTL_ADDON_OPTIONS_FILE": str(options_file)})
    assert result.returncode == 0, result.stderr
    assert f"THERMOCTL_SECRET_KEY={tricky}" in result.stdout


def test_secrets_do_not_appear_on_stderr(tmp_path: Path) -> None:
    """Kein `set -x` über dem Optionsblock, kein Echo der Werte (Grundsatz 2)."""
    options_file = tmp_path / "options.json"
    options_file.write_text(json.dumps({"secret_key": "s3hr-geheim-und-lang-genug"}))
    result = _run_entrypoint(tmp_path, {"THERMOCTL_ADDON_OPTIONS_FILE": str(options_file)})
    assert result.returncode == 0, result.stderr
    assert "s3hr-geheim-und-lang-genug" not in result.stderr


def test_a_broken_options_file_aborts_the_start_instead_of_starting_half_configured(
    tmp_path: Path,
) -> None:
    """`set -e` muss den fehlschlagenden Python-Aufruf tatsächlich abbrechen -- nicht nur
    das `eval` mit leerem Text erfolgreich aussehen lassen."""
    options_file = tmp_path / "options.json"
    options_file.write_text("das ist kein json")
    result = _run_entrypoint(tmp_path, {"THERMOCTL_ADDON_OPTIONS_FILE": str(options_file)})
    assert result.returncode != 0
    assert "THERMOCTL_" not in result.stdout


def test_an_unreadable_options_file_aborts_the_start_instead_of_starting_half_configured(
    tmp_path: Path,
) -> None:
    """Der aus dem Betrieb gemeldete Fehler: der Supervisor legt options.json als root an,
    nur für root lesbar. Solange der Container das nicht lesen kann, muss der Start
    abbrechen, mit einer verständlichen Meldung -- und `alembic`/`thermoctl` dürfen
    nicht laufen, auch nicht ohne eine einzige Einstellung."""
    options_file = tmp_path / "options.json"
    options_file.write_text(json.dumps({"secret_key": "x" * 32}))
    options_file.chmod(0o000)
    try:
        result = _run_entrypoint(tmp_path, {"THERMOCTL_ADDON_OPTIONS_FILE": str(options_file)})
    finally:
        options_file.chmod(0o600)  # sonst kann pytest die Datei am Ende nicht aufräumen
    assert result.returncode != 0
    assert "THERMOCTL_" not in result.stdout
    assert "nicht lesbar" in result.stderr
    assert "Permission denied" in result.stderr


def test_a_root_start_drops_to_the_unprivileged_user_before_alembic_and_the_service(
    tmp_path: Path,
) -> None:
    """Simuliert den Home-Assistant-Add-on-Betrieb: der Container startet als root (siehe
    Dockerfile), damit er /data/options.json und /data selbst lesen bzw. beschreibbar
    machen kann -- gibt die Rechte aber vor `alembic` und dem Dienst wieder ab. `id`,
    `chown` und `setpriv` sind hier Attrappen (siehe `_fake_bin`): das Verhalten von
    `setpriv` selbst zu prüfen ist nicht Aufgabe dieses Tests, wohl aber, dass
    entrypoint.sh es mit dem richtigen Zielbenutzer aufruft, `chown` auf das
    Datenverzeichnis anwendet, dabei nur einmal durchläuft (keine Endlosschleife durch
    den Wiedereinstieg via `exec ... "$0"`) und die aus der Optionsdatei gelesenen Werte
    danach immer noch beim Dienst ankommen.

    Prüft zusätzlich, dass die Optionsdatei dabei nur einmal gelesen wird -- als root,
    vor dem Rechteabgeben. Ein zweiter Versuch nach dem Wiedereinstieg wäre in der echten
    Anlage der aus dem Betrieb gemeldete Fehler: die Datei ist dann root:root 600, für
    den unprivilegierten Benutzer nicht mehr lesbar, und der zweite Versuch schlüge fehl,
    obwohl der erste (als root) schon erfolgreich war."""
    options_file = tmp_path / "options.json"
    options_file.write_text(json.dumps({"secret_key": "z" * 32, "log_level": "DEBUG"}))
    aufrufprotokoll = tmp_path / "aufrufe.log"
    result = _run_entrypoint(
        tmp_path,
        {
            "THERMOCTL_ADDON_OPTIONS_FILE": str(options_file),
            "THERMOCTL_TEST_ALS_ROOT": "1",
            "THERMOCTL_TEST_AUFRUFPROTOKOLL": str(aufrufprotokoll),
            "THERMOCTL_DATA_DIR": str(tmp_path / "data"),
        },
    )
    assert result.returncode == 0, result.stderr
    assert "THERMOCTL_SECRET_KEY=" + "z" * 32 in result.stdout
    assert "THERMOCTL_LOG_LEVEL=DEBUG" in result.stdout

    protokoll = aufrufprotokoll.read_text().splitlines()
    assert protokoll.count(f"chown thermoctl:thermoctl {tmp_path / 'data'}") == 1
    setpriv_aufrufe = [zeile for zeile in protokoll if zeile.startswith("setpriv ")]
    assert len(setpriv_aufrufe) == 1
    assert "--reuid=thermoctl" in setpriv_aufrufe[0]
    assert "--regid=thermoctl" in setpriv_aufrufe[0]
    assert "--init-groups" in setpriv_aufrufe[0]
    python3_aufrufe = [zeile for zeile in protokoll if zeile.startswith("python3 ")]
    assert python3_aufrufe.count(f"python3 {OPTIONEN_SKRIPT}") == 1
    assert python3_aufrufe.count(f"python3 {INGRESS_SKRIPT}") == 1


def test_the_script_that_ships_in_the_image_is_the_one_under_test() -> None:
    """Bindeglied zum Dockerfile: das Skript, das die Tests hier prüfen, ist dasselbe,
    das `docker/Dockerfile` in das Abbild kopiert -- unter demselben Pfad, den
    `docker/entrypoint.sh` aufruft."""
    dockerfile = (ROOT / "docker" / "Dockerfile").read_text()
    entrypoint = ENTRYPOINT.read_text()
    assert "docker/thermoctl_optionen.py /usr/local/bin/thermoctl_optionen.py" in dockerfile
    assert "/usr/local/bin/thermoctl_optionen.py" in entrypoint
    assert OPTIONEN_SKRIPT.exists()


def test_the_ingress_script_that_ships_in_the_image_is_the_one_under_test() -> None:
    """Dasselbe Bindeglied wie oben, für das Ingress-Skript."""
    dockerfile = (ROOT / "docker" / "Dockerfile").read_text()
    entrypoint = ENTRYPOINT.read_text()
    assert "docker/thermoctl_ingress.py /usr/local/bin/thermoctl_ingress.py" in dockerfile
    assert "/usr/local/bin/thermoctl_ingress.py" in entrypoint
    assert INGRESS_SKRIPT.exists()


def test_without_supervisor_token_ingress_root_path_stays_unset(tmp_path: Path) -> None:
    """Gewöhnlicher docker-compose-Betrieb ohne SUPERVISOR_TOKEN: keine Abfrage, kein
    THERMOCTL_ROOT_PATH in der Umgebung, mit der `thermoctl` gestartet wird."""
    missing = tmp_path / "options.json"
    result = _run_entrypoint(
        tmp_path,
        {
            "THERMOCTL_ADDON_OPTIONS_FILE": str(missing),
            "THERMOCTL_DATABASE_URL": "sqlite:///./eigene.db",
            "THERMOCTL_SECRET_KEY": "x" * 32,
        },
    )
    assert result.returncode == 0, result.stderr
    assert "THERMOCTL_ROOT_PATH" not in result.stdout


def test_supervisor_token_but_operator_set_root_path_wins(tmp_path: Path) -> None:
    """Ein Betreiber, der THERMOCTL_ROOT_PATH selbst gesetzt hat, gewinnt -- auch wenn ein
    SUPERVISOR_TOKEN vorhanden wäre. Zeigt via eine garantiert unerreichbare
    Supervisor-Adresse: würde trotzdem abgefragt, liefe der Test in die
    Zeitüberschreitung statt sofort durchzulaufen."""
    missing = tmp_path / "options.json"
    result = _run_entrypoint(
        tmp_path,
        {
            "THERMOCTL_ADDON_OPTIONS_FILE": str(missing),
            "THERMOCTL_DATABASE_URL": "sqlite:///./eigene.db",
            "THERMOCTL_SECRET_KEY": "x" * 32,
            "THERMOCTL_ROOT_PATH": "/vom-betreiber-gesetzt",
            "SUPERVISOR_TOKEN": "mein-token",
            "THERMOCTL_INGRESS_SUPERVISOR_URL": "http://127.0.0.1:1/",
        },
    )
    assert result.returncode == 0, result.stderr
    assert "THERMOCTL_ROOT_PATH=/vom-betreiber-gesetzt" in result.stdout


def test_supervisor_token_with_valid_ingress_entry_sets_root_path(tmp_path: Path) -> None:
    """End-zu-Ende durch die echte Shell: ein Stellvertreter-Supervisor liefert einen
    gültigen ingress_entry, der Werte kommt bis zum (Fake-)`thermoctl`-Prozess durch."""
    import http.server
    import json as _json
    import threading

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(
                _json.dumps(
                    {"result": "ok", "data": {"ingress_entry": "/api/hassio_ingress/deadbeef"}}
                ).encode()
            )

        def log_message(self, format: str, *args: object) -> None:  # noqa: A002
            pass

    server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        missing = tmp_path / "options.json"
        result = _run_entrypoint(
            tmp_path,
            {
                "THERMOCTL_ADDON_OPTIONS_FILE": str(missing),
                "THERMOCTL_DATABASE_URL": "sqlite:///./eigene.db",
                "THERMOCTL_SECRET_KEY": "x" * 32,
                "SUPERVISOR_TOKEN": "mein-token",
                "THERMOCTL_INGRESS_SUPERVISOR_URL": f"http://127.0.0.1:{server.server_port}/",
            },
        )
    finally:
        server.shutdown()
        thread.join()
    assert result.returncode == 0, result.stderr
    assert "THERMOCTL_ROOT_PATH=/api/hassio_ingress/deadbeef" in result.stdout
    assert "mein-token" not in result.stdout
    assert "mein-token" not in result.stderr


# Obergrenze für alles, worauf ein Test wartet. Großzügig, weil die Testsuite unter Last
# läuft; die Tests hängen an Dateien und Signalen, nicht an Wanduhrzeit.
FRIST = 30.0

# Das Abbild nutzt dash als /bin/sh; wo er vorhanden ist, läuft der Portmodus zusätzlich
# unter ihm, damit kein Bashismus unbemerkt bleibt.
SHELLS = [pfad for pfad in ("/bin/sh", "/bin/dash", "/usr/bin/dash") if Path(pfad).exists()]

_WARTEN_BIS_STOPPDATEI = (
    "#!/bin/sh\n"
    'echo $$ > "$THERMOCTL_TEST_PID_DIR/$(basename "$0").pid"\n'
    'while [ ! -e "$THERMOCTL_TEST_STOPP" ]; do sleep 0.05; done\n'
    'exit "${THERMOCTL_TEST_EXIT_CODE_%s:-0}"\n'
)


def _port_mode_env(tmp_path: Path, bin_dir: Path, extra: dict[str, str]) -> dict[str, str]:
    pid_dir = tmp_path / "pids"
    pid_dir.mkdir(exist_ok=True)
    return {
        "PATH": f"{bin_dir}:/usr/bin:/bin",
        "THERMOCTL_INGRESS_SCRIPT": str(INGRESS_SKRIPT),
        "THERMOCTL_MCP_MODE": "port",
        "THERMOCTL_TEST_PID_DIR": str(pid_dir),
        "THERMOCTL_TEST_STOPP": str(tmp_path / "stopp"),
        **extra,
    }


def _wait_for(path: Path) -> None:
    ende = time.monotonic() + FRIST
    while not path.exists():
        assert time.monotonic() < ende, f"{path} wurde nie angelegt"
        time.sleep(0.05)


def _process_gone(pid: int) -> bool:
    ende = time.monotonic() + FRIST
    while time.monotonic() < ende:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return True
        time.sleep(0.05)
    return False


@pytest.mark.parametrize("shell", SHELLS)
def test_port_mode_starts_http_mcp_and_stops_with_first_process(tmp_path: Path, shell: str) -> None:
    """Der zweite Listener startet mit --http; Ende eines Kindes beendet den Start -- und
    zwar mit Fehlercode, auch wenn das Kind selbst 0 meldete."""
    bin_dir = _fake_bin(tmp_path)
    marker = tmp_path / "mcp-argumente"
    _make_executable(bin_dir / "thermoctl", _WARTEN_BIS_STOPPDATEI % "WEB")
    _make_executable(
        bin_dir / "thermoctl-mcp",
        '#!/bin/sh\nprintf "%s" "$1" > "$THERMOCTL_TEST_MCP_MARKER"\n',
    )
    result = subprocess.run(  # noqa: S603
        [shell, str(ENTRYPOINT)],
        env=_port_mode_env(tmp_path, bin_dir, {"THERMOCTL_TEST_MCP_MARKER": str(marker)}),
        capture_output=True,
        text=True,
        timeout=FRIST,
    )
    assert result.returncode == 1
    assert marker.read_text() == "--http"
    assert "'mcp'" in result.stderr


# Läuft, bis der Entrypoint ihn beendet; die Stoppdatei ignoriert er. `exec sleep` behält die
# PID und hinterlässt kein Enkelkind, das die Pipes des Tests offen halten könnte.
_LAUFEN_BIS_BEENDET = (
    "#!/bin/sh\n"
    'echo $$ > "$THERMOCTL_TEST_PID_DIR/$(basename "$0").pid"\n'
    "exec sleep 3600\n"
)


def _kill_children(pid_dir: Path) -> None:
    """Beendet jeden Kindprozess aus den PID-Dateien, auch einen angehaltenen."""
    for pid_file in pid_dir.glob("*.pid"):
        try:
            pid = int(pid_file.read_text())
        except (OSError, ValueError):  # pragma: no cover - Datei halb geschrieben
            continue
        for sig in (signal.SIGCONT, signal.SIGKILL):
            with contextlib.suppress(ProcessLookupError):
                os.kill(pid, sig)


def _reap(proc: subprocess.Popen[bytes], pid_dir: Path) -> None:
    """Räumt auf, ohne hängen zu können: erst die Kinder, dann das Skript, nur mit Frist."""
    _kill_children(pid_dir)
    if proc.poll() is None:
        proc.kill()
    proc.wait(timeout=FRIST)
    for stream in (proc.stdout, proc.stderr):
        if stream is not None:
            stream.close()


@pytest.mark.parametrize("shell", SHELLS)
def test_port_mode_passes_on_the_exit_code_of_the_crashed_child(tmp_path: Path, shell: str) -> None:
    """Der Web-Dienst endet mit 3, der MCP-Prozess läuft weiter: das Skript reicht die 3
    durch und beendet den noch laufenden MCP-Prozess."""
    bin_dir = _fake_bin(tmp_path)
    _make_executable(bin_dir / "thermoctl", _WARTEN_BIS_STOPPDATEI % "WEB")
    _make_executable(bin_dir / "thermoctl-mcp", _LAUFEN_BIS_BEENDET)
    env = _port_mode_env(tmp_path, bin_dir, {"THERMOCTL_TEST_EXIT_CODE_WEB": "3"})
    pid_dir = Path(env["THERMOCTL_TEST_PID_DIR"])
    proc = subprocess.Popen(  # noqa: S603
        [shell, str(ENTRYPOINT)],
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        _wait_for(pid_dir / "thermoctl.pid")
        _wait_for(pid_dir / "thermoctl-mcp.pid")
        mcp_pid = int((pid_dir / "thermoctl-mcp.pid").read_text())
        Path(env["THERMOCTL_TEST_STOPP"]).write_text("")
        code = proc.wait(timeout=FRIST)
        mcp_gone = _process_gone(mcp_pid)
    finally:
        _reap(proc, pid_dir)
    assert code == 3
    assert mcp_gone, "der MCP-Prozess läuft nach dem Ende des Skripts noch"


@pytest.mark.parametrize("shell", SHELLS)
def test_port_mode_stops_cleanly_on_sigterm_without_busy_loop(tmp_path: Path, shell: str) -> None:
    bin_dir = _fake_bin(tmp_path)
    _make_executable(bin_dir / "thermoctl", _WARTEN_BIS_STOPPDATEI % "WEB")
    _make_executable(bin_dir / "thermoctl-mcp", _WARTEN_BIS_STOPPDATEI % "MCP")
    env = _port_mode_env(tmp_path, bin_dir, {})
    pid_dir = Path(env["THERMOCTL_TEST_PID_DIR"])
    proc = subprocess.Popen(  # noqa: S603
        [shell, str(ENTRYPOINT)],
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
    )
    kinder: list[int] = []
    try:
        _wait_for(pid_dir / "thermoctl.pid")
        _wait_for(pid_dir / "thermoctl-mcp.pid")
        kinder = [
            int((pid_dir / "thermoctl.pid").read_text()),
            int((pid_dir / "thermoctl-mcp.pid").read_text()),
        ]
        cpu_vorher = resource.getrusage(resource.RUSAGE_CHILDREN)
        start = time.monotonic()
        proc.send_signal(signal.SIGTERM)
        # Das Skript selbst muss enden. Die Frist ist großzügig; der Fehler von früher war
        # ein Skript, das gar nicht mehr endete.
        code = proc.wait(timeout=FRIST)
        dauer = time.monotonic() - start
        cpu_nachher = resource.getrusage(resource.RUSAGE_CHILDREN)
        assert proc.stderr is not None
        stderr = proc.stderr.read()
    finally:
        _reap(proc, pid_dir)
    assert code == 143
    assert dauer < 10
    cpu = (cpu_nachher.ru_utime - cpu_vorher.ru_utime) + (
        cpu_nachher.ru_stime - cpu_vorher.ru_stime
    )
    assert cpu < 1.0, f"Busy-Loop? {cpu:.2f} s CPU-Zeit"
    assert len(stderr) < 2000
    # (b) Die Kinder sind danach beendet.
    for pid in kinder:
        assert _process_gone(pid), f"Kind {pid} läuft noch"


def _sigterm_ignorieren() -> None:  # pragma: no cover - läuft im Kindprozess vor exec
    signal.signal(signal.SIGTERM, signal.SIG_IGN)


@pytest.mark.parametrize("shell", SHELLS)
def test_port_mode_a_late_second_end_report_does_not_hang(tmp_path: Path, shell: str) -> None:
    """Enden Web und MCP gleichzeitig, liest die Leseschleife die erste Meldung und beendet
    beide Teil-Shells per SIGTERM. Trifft das Signal die zweite Teil-Shell kurz *vor* dem
    Öffnen der FIFO, läuft ihr Trap und ihr Öffnen blockiert danach ohne Leser für immer;
    `wait` im Entrypoint hing mit (Karten 1B735268, 55BBF5A2: CI-Zeitüberschreitungen unter
    dash). Das Zeitfenster ist Mikrosekunden breit; hier wird es festgezogen: SIGTERM ist
    schon beim Start ignoriert (dann greift kein `trap`), und die zweite Meldung kommt
    erst, nachdem die erste gelesen ist. Der Entrypoint muss trotzdem enden."""
    bin_dir = _fake_bin(tmp_path)
    stopp_mcp = tmp_path / "stopp-mcp"
    _make_executable(bin_dir / "thermoctl", _WARTEN_BIS_STOPPDATEI % "WEB")
    _make_executable(
        bin_dir / "thermoctl-mcp",
        "#!/bin/sh\n"
        'echo $$ > "$THERMOCTL_TEST_PID_DIR/$(basename "$0").pid"\n'
        'while [ ! -e "$THERMOCTL_TEST_STOPP_MCP" ]; do sleep 0.05; done\n',
    )
    env = _port_mode_env(tmp_path, bin_dir, {"THERMOCTL_TEST_STOPP_MCP": str(stopp_mcp)})
    pid_dir = Path(env["THERMOCTL_TEST_PID_DIR"])
    proc = subprocess.Popen(  # noqa: S603
        [shell, str(ENTRYPOINT)],
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        preexec_fn=_sigterm_ignorieren,  # noqa: PLW1509 - nur ein Signal, kein Thread-Zustand
    )
    try:
        _wait_for(pid_dir / "thermoctl.pid")
        _wait_for(pid_dir / "thermoctl-mcp.pid")
        web = int((pid_dir / "thermoctl.pid").read_text())
        Path(env["THERMOCTL_TEST_STOPP"]).write_text("")
        assert _process_gone(web)
        # Die erste Meldung ist geschrieben, sobald der Web-Dienst endet; danach braucht die
        # Leseschleife Mikrosekunden. Die Pause schließt aus, dass beide Meldungen auf
        # denselben Lesevorgang treffen -- genau den Fall, der den Hänger früher verbarg.
        time.sleep(0.5)
        stopp_mcp.write_text("")
        code = proc.wait(timeout=10)
    finally:
        _reap(proc, pid_dir)
    assert code == 1


# --- Matter-Bridge im selben Abbild (THERMOCTL_MATTER_BRIDGE=on) ----------------------------
#
# Die Bridge ist experimentell. Ein Absturz oder eine Fehlkonfiguration darf thermoctl nicht
# stoppen -- anders als beim MCP-Dienst, dessen Ende den Container beendet. Die Attrappe
# `node` trägt ihre Pfade fest im Skript, weil der Entrypoint der Bridge die
# THERMOCTL_*-Variablen bewusst vorenthält (ein Test könnte sie sonst nicht lesen).

_BRIDGE_SKRIPT = "/opt/matter-bridge/main.mjs"


def _node_attrappe(
    bin_dir: Path, pid_dir: Path, *, exit_code: int | None = None, ignoriert_term: bool = False
) -> None:
    """`node` schreibt PID, Argumente und die für ihn sichtbare Umgebung nach `pid_dir`,
    meldet sich zuletzt mit `node-gestartet` und läuft dann, bis der Entrypoint ihn beendet
    (oder endet sofort mit `exit_code`)."""
    ende = f"exit {exit_code}\n" if exit_code is not None else "exec sleep 3600\n"
    _make_executable(
        bin_dir / "node",
        "#!/bin/sh\n"
        f'echo $$ > "{pid_dir}/node.pid"\n'
        f'printf "%s\\n" "$@" > "{pid_dir}/node-args"\n'
        f"env | grep -E '^(THERMOCTL_|SUPERVISOR_TOKEN|MATTER_BRIDGE_|NODE_OPTIONS)' | sort"
        f' > "{pid_dir}/node-env"\n'
        # Das Signalverhalten muss stehen, bevor der Test sein Signal schickt.
        + ("trap '' TERM\n" if ignoriert_term else "")
        + f': > "{pid_dir}/node-gestartet"\n'
        + ende,
    )


def _thermoctl_wartet_auf_node(bin_dir: Path, pid_dir: Path, exit_code: int = 0) -> None:
    """`thermoctl` endet erst, wenn die Attrappe `node` gestartet ist -- sonst beendet der
    Entrypoint die Bridge, bevor sie etwas aufgezeichnet hat."""
    _make_executable(
        bin_dir / "thermoctl",
        "#!/bin/sh\n"
        f'while [ ! -e "{pid_dir}/node-gestartet" ]; do sleep 0.05; done\n'
        "env | grep '^THERMOCTL_' | sort\n"
        f"exit {exit_code}\n",
    )


def _bridge_env(tmp_path: Path, bin_dir: Path, extra: dict[str, str]) -> dict[str, str]:
    return {
        "PATH": f"{bin_dir}:/usr/bin:/bin",
        "THERMOCTL_INGRESS_SCRIPT": str(INGRESS_SKRIPT),
        "THERMOCTL_DATA_DIR": str(tmp_path / "data"),
        **extra,
    }


def _run_bridge_entrypoint(
    tmp_path: Path, bin_dir: Path, extra: dict[str, str]
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # noqa: S603
        ["/bin/sh", str(ENTRYPOINT)],
        env=_bridge_env(tmp_path, bin_dir, extra),
        capture_output=True,
        text=True,
        timeout=FRIST,
    )


def _bridge_dirs(tmp_path: Path) -> tuple[Path, Path]:
    bin_dir = _fake_bin(tmp_path)
    pid_dir = tmp_path / "pids"
    pid_dir.mkdir()
    return bin_dir, pid_dir


def test_the_matter_bridge_stays_off_by_default(tmp_path: Path) -> None:
    bin_dir, pid_dir = _bridge_dirs(tmp_path)
    _node_attrappe(bin_dir, pid_dir)
    for extra in ({}, {"THERMOCTL_MATTER_BRIDGE": "off"}):
        result = _run_bridge_entrypoint(tmp_path, bin_dir, extra)
        assert result.returncode == 0, result.stderr
        assert not (pid_dir / "node-gestartet").exists()
        assert not (tmp_path / "data" / "matter-bridge").exists()


def test_an_invalid_matter_bridge_switch_warns_and_stays_off(tmp_path: Path) -> None:
    """Ein Tippfehler darf thermoctl nicht am Start hindern, aber auch nicht stumm bleiben."""
    bin_dir, pid_dir = _bridge_dirs(tmp_path)
    _node_attrappe(bin_dir, pid_dir)
    result = _run_bridge_entrypoint(tmp_path, bin_dir, {"THERMOCTL_MATTER_BRIDGE": "ja"})
    assert result.returncode == 0, result.stderr
    assert "THERMOCTL_MATTER_BRIDGE" in result.stderr
    assert "ungültig" in result.stderr
    assert "'ja'" not in result.stderr
    assert not (pid_dir / "node-gestartet").exists()


def test_the_matter_bridge_starts_with_private_storage_below_the_data_directory(
    tmp_path: Path,
) -> None:
    bin_dir, pid_dir = _bridge_dirs(tmp_path)
    _node_attrappe(bin_dir, pid_dir)
    _thermoctl_wartet_auf_node(bin_dir, pid_dir)
    result = _run_bridge_entrypoint(
        tmp_path,
        bin_dir,
        {"THERMOCTL_MATTER_BRIDGE": "on", "THERMOCTL_MATTER_BRIDGE_SCRIPT": _BRIDGE_SKRIPT},
    )
    assert result.returncode == 0, result.stderr
    assert (pid_dir / "node-args").read_text().splitlines() == [_BRIDGE_SKRIPT]
    speicher = tmp_path / "data" / "matter-bridge"
    node_env = (pid_dir / "node-env").read_text()
    assert f"MATTER_BRIDGE_STORAGE_DIR={speicher}" in node_env
    assert stat.S_IMODE(speicher.stat().st_mode) == 0o700
    # Matter.js-Speicher nutzt node:sqlite; die Warnung stünde sonst bei jedem Start im Log.
    assert "NODE_OPTIONS=--disable-warning=ExperimentalWarning" in node_env
    # thermoctl selbst bekommt davon nichts in die Umgebung.
    assert "NODE_OPTIONS" not in result.stdout


@pytest.mark.parametrize("operator_set", [False, True])
def test_an_unfinished_storage_restore_keeps_the_bridge_off(
    tmp_path: Path, operator_set: bool,
) -> None:
    """A fresh storage directory would mean a new fabric: neither create nor use one."""
    bin_dir, pid_dir = _bridge_dirs(tmp_path)
    _node_attrappe(bin_dir, pid_dir)
    speicher = tmp_path / ("eigener-speicher" if operator_set else "data/matter-bridge")
    speicher.parent.mkdir(exist_ok=True)
    Path(f"{speicher}.restore-pending").touch()
    extra = {"THERMOCTL_MATTER_BRIDGE": "on", "THERMOCTL_MATTER_BRIDGE_SCRIPT": _BRIDGE_SKRIPT}
    if operator_set:
        extra["MATTER_BRIDGE_STORAGE_DIR"] = f"{speicher}/"
    result = _run_bridge_entrypoint(tmp_path, bin_dir, extra)
    assert result.returncode == 0, result.stderr
    assert "unvollständig" in result.stderr
    assert not (pid_dir / "node-gestartet").exists()
    assert not speicher.exists()


def test_an_operator_set_storage_directory_wins(tmp_path: Path) -> None:
    bin_dir, pid_dir = _bridge_dirs(tmp_path)
    _node_attrappe(bin_dir, pid_dir)
    _thermoctl_wartet_auf_node(bin_dir, pid_dir)
    eigenes = tmp_path / "eigener-speicher"
    result = _run_bridge_entrypoint(
        tmp_path,
        bin_dir,
        {"THERMOCTL_MATTER_BRIDGE": "on", "MATTER_BRIDGE_STORAGE_DIR": str(eigenes)},
    )
    assert result.returncode == 0, result.stderr
    assert f"MATTER_BRIDGE_STORAGE_DIR={eigenes}" in (pid_dir / "node-env").read_text()
    assert not (tmp_path / "data" / "matter-bridge").exists()


def test_the_matter_bridge_gets_no_thermoctl_secrets(tmp_path: Path) -> None:
    """Die Bridge braucht nur ihre MATTER_BRIDGE_*-Einstellungen. Geheimnisse von thermoctl
    (Schlüssel, Datenbank, Supervisor-Token) bleiben im thermoctl-Prozess; ihr eigenes
    Passwort erscheint nirgends im Log (Grundsatz 2)."""
    bin_dir, pid_dir = _bridge_dirs(tmp_path)
    _node_attrappe(bin_dir, pid_dir)
    _thermoctl_wartet_auf_node(bin_dir, pid_dir)
    result = _run_bridge_entrypoint(
        tmp_path,
        bin_dir,
        {
            "THERMOCTL_MATTER_BRIDGE": "on",
            "THERMOCTL_SECRET_KEY": "k" * 32,
            "THERMOCTL_DATABASE_URL": "mysql+pymysql://u:db-passwort@db/x",
            "SUPERVISOR_TOKEN": "supervisor-geheimnis",
            "THERMOCTL_INGRESS_SUPERVISOR_URL": "http://127.0.0.1:1/",
            "MATTER_BRIDGE_MQTT_URL": "mqtt://broker.example.lan:1883",
            "MATTER_BRIDGE_MQTT_PASSWORD": "bridge-passwort-geheim",
        },
    )
    assert result.returncode == 0, result.stderr
    node_env = (pid_dir / "node-env").read_text()
    assert "MATTER_BRIDGE_MQTT_URL=mqtt://broker.example.lan:1883" in node_env
    assert "MATTER_BRIDGE_MQTT_PASSWORD=bridge-passwort-geheim" in node_env
    assert "THERMOCTL_" not in node_env
    assert "SUPERVISOR_TOKEN" not in node_env
    # thermoctl selbst behält seine Umgebung.
    assert "THERMOCTL_SECRET_KEY=" + "k" * 32 in result.stdout
    for text in (result.stdout, result.stderr):
        assert "bridge-passwort-geheim" not in text


def _start_bridge_stack(
    tmp_path: Path,
    shell: str,
    modus: str,
    *,
    node_exit: int | None = None,
    extra_env: dict[str, str] | None = None,
    stderr_datei: Path | None = None,
) -> tuple[subprocess.Popen[bytes], dict[str, str], Path]:
    """Startet den Entrypoint mit Bridge; `thermoctl` (und im Portmodus `thermoctl-mcp`)
    laufen, bis die Stoppdatei angelegt wird."""
    bin_dir, pid_dir = _bridge_dirs(tmp_path)
    _node_attrappe(bin_dir, pid_dir, exit_code=node_exit)
    _make_executable(bin_dir / "thermoctl", _WARTEN_BIS_STOPPDATEI % "WEB")
    _make_executable(bin_dir / "thermoctl-mcp", _WARTEN_BIS_STOPPDATEI % "MCP")
    extra = {"THERMOCTL_MATTER_BRIDGE": "on", **(extra_env or {})}
    if modus == "port":
        extra["THERMOCTL_MCP_MODE"] = "port"
    env = {
        **_bridge_env(tmp_path, bin_dir, extra),
        "THERMOCTL_TEST_PID_DIR": str(pid_dir),
        "THERMOCTL_TEST_STOPP": str(tmp_path / "stopp"),
    }
    stderr = stderr_datei.open("wb") if stderr_datei is not None else subprocess.DEVNULL
    proc = subprocess.Popen(  # noqa: S603
        [shell, str(ENTRYPOINT)],
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=stderr,
    )
    return proc, env, pid_dir


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


@pytest.mark.parametrize("modus", ["web", "port"])
@pytest.mark.parametrize("shell", SHELLS)
def test_a_crashing_matter_bridge_does_not_stop_thermoctl(
    tmp_path: Path, shell: str, modus: str
) -> None:
    """Die Bridge endet mit Code 7: das steht laut im Log, thermoctl (und im Portmodus
    auch der MCP-Dienst) läuft weiter und endet erst aus eigenem Anlass."""
    stderr_datei = tmp_path / "stderr.log"
    proc, env, pid_dir = _start_bridge_stack(
        tmp_path, shell, modus, node_exit=7, stderr_datei=stderr_datei
    )
    try:
        _wait_for(pid_dir / "thermoctl.pid")
        ende = time.monotonic() + FRIST
        while "Matter-Bridge beendet" not in stderr_datei.read_text():
            assert time.monotonic() < ende, "keine Meldung zum Ende der Bridge"
            time.sleep(0.05)
        meldung = stderr_datei.read_text()
        assert "Code 7" in meldung
        assert "thermoctl läuft weiter" in meldung
        assert proc.poll() is None, "der Entrypoint endete mit der Bridge"
        assert _alive(int((pid_dir / "thermoctl.pid").read_text()))
        if modus == "port":
            mcp_pid = pid_dir / "thermoctl-mcp.pid"
            _wait_for(mcp_pid)
            assert _alive(int(mcp_pid.read_text()))
        Path(env["THERMOCTL_TEST_STOPP"]).write_text("")
        code = proc.wait(timeout=FRIST)
    finally:
        _reap(proc, pid_dir)
    # web: thermoctl endete mit 0 und wird so durchgereicht; port: ein Ende ist dort immer 1.
    assert code == (0 if modus == "web" else 1)


@pytest.mark.parametrize("modus", ["web", "port"])
@pytest.mark.parametrize("shell", SHELLS)
def test_sigterm_stops_thermoctl_and_the_matter_bridge(
    tmp_path: Path, shell: str, modus: str
) -> None:
    proc, _env, pid_dir = _start_bridge_stack(tmp_path, shell, modus)
    try:
        _wait_for(pid_dir / "thermoctl.pid")
        _wait_for(pid_dir / "node-gestartet")
        kinder = [
            int((pid_dir / "thermoctl.pid").read_text()),
            int((pid_dir / "node.pid").read_text()),
        ]
        if modus == "port":
            _wait_for(pid_dir / "thermoctl-mcp.pid")
            kinder.append(int((pid_dir / "thermoctl-mcp.pid").read_text()))
        start = time.monotonic()
        proc.send_signal(signal.SIGTERM)
        code = proc.wait(timeout=FRIST)
        dauer = time.monotonic() - start
        gone = [_process_gone(pid) for pid in kinder]
    finally:
        _reap(proc, pid_dir)
    assert code == 143
    assert dauer < 10
    assert all(gone), f"Kinder laufen noch: {list(zip(kinder, gone, strict=True))}"


@pytest.mark.parametrize("shell", SHELLS)
def test_the_matter_bridge_stops_when_thermoctl_ends(tmp_path: Path, shell: str) -> None:
    """Endet thermoctl, endet der Container mit dessen Code -- die Bridge läuft nicht allein
    weiter."""
    proc, env, pid_dir = _start_bridge_stack(
        tmp_path, shell, "web", extra_env={"THERMOCTL_TEST_EXIT_CODE_WEB": "4"}
    )
    try:
        _wait_for(pid_dir / "node-gestartet")
        node_pid = int((pid_dir / "node.pid").read_text())
        Path(env["THERMOCTL_TEST_STOPP"]).write_text("")
        code = proc.wait(timeout=FRIST)
        node_weg = _process_gone(node_pid)
    finally:
        _reap(proc, pid_dir)
    assert node_weg, "die Bridge läuft nach dem Ende von thermoctl noch"
    assert code == 4


@pytest.mark.parametrize("shell", SHELLS)
def test_sigterm_reaches_the_bridge_while_thermoctl_still_shuts_down(
    tmp_path: Path, shell: str
) -> None:
    """Braucht thermoctl zum Herunterfahren lange, darf die Bridge ihr SIGTERM nicht erst
    danach bekommen -- sonst trifft sie Dockers SIGKILL, bevor sie ihren Speicher schließt."""
    bin_dir, pid_dir = _bridge_dirs(tmp_path)
    _node_attrappe(bin_dir, pid_dir)
    _make_executable(
        bin_dir / "thermoctl",
        "#!/bin/sh\n"
        "trap '' TERM\n"
        f'echo $$ > "{pid_dir}/thermoctl.pid"\n'
        f'while [ ! -e "{tmp_path}/stopp" ]; do sleep 0.05; done\n',
    )
    proc = subprocess.Popen(  # noqa: S603
        [shell, str(ENTRYPOINT)],
        env=_bridge_env(tmp_path, bin_dir, {"THERMOCTL_MATTER_BRIDGE": "on"}),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        _wait_for(pid_dir / "thermoctl.pid")
        _wait_for(pid_dir / "node-gestartet")
        node_pid = int((pid_dir / "node.pid").read_text())
        proc.send_signal(signal.SIGTERM)
        node_weg = _process_gone(node_pid)
        thermoctl_laeuft = _alive(int((pid_dir / "thermoctl.pid").read_text()))
        (tmp_path / "stopp").write_text("")
        code = proc.wait(timeout=FRIST)
    finally:
        (tmp_path / "stopp").write_text("")
        _reap(proc, pid_dir)
    assert node_weg, "die Bridge bekam kein SIGTERM, solange thermoctl noch herunterfuhr"
    assert thermoctl_laeuft
    assert code == 143


@pytest.mark.parametrize("shell", SHELLS)
def test_a_hanging_bridge_does_not_keep_the_container_open(tmp_path: Path, shell: str) -> None:
    """Reagiert die Bridge nicht auf SIGTERM, wird sie nach kurzer Frist hart beendet:
    sonst bliebe der Container nach dem Ende von thermoctl offen und die Restart-Policy
    griffe nie."""
    bin_dir, pid_dir = _bridge_dirs(tmp_path)
    _node_attrappe(bin_dir, pid_dir, ignoriert_term=True)
    _thermoctl_wartet_auf_node(bin_dir, pid_dir, exit_code=4)
    proc = subprocess.Popen(  # noqa: S603
        [shell, str(ENTRYPOINT)],
        env=_bridge_env(tmp_path, bin_dir, {"THERMOCTL_MATTER_BRIDGE": "on"}),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        code = proc.wait(timeout=FRIST / 2)
        node_weg = _process_gone(int((pid_dir / "node.pid").read_text()))
    finally:
        _reap(proc, pid_dir)
    assert code == 4
    assert node_weg, "die hängende Bridge läuft weiter"


def test_the_image_carries_the_matter_bridge_instead_of_a_separate_container() -> None:
    """Bindeglied zum Dockerfile: Pfad der Bridge im Abbild, Node-Laufzeit, Abhängigkeiten
    ohne Entwicklungspakete -- und kein eigenes Dockerfile mehr (Entscheidung des
    Projektinhabers 2026-11-29: Feature von thermoctl, kein gesonderter Container)."""
    dockerfile = (ROOT / "docker" / "Dockerfile").read_text()
    entrypoint = ENTRYPOINT.read_text()
    assert "/opt/matter-bridge" in dockerfile
    assert "/opt/matter-bridge/main.mjs" in entrypoint
    assert "npm ci --omit=dev" in dockerfile
    assert "COPY --from=" in dockerfile and "/usr/local/bin/node" in dockerfile
    assert not (ROOT / "matter-bridge" / "Dockerfile").exists()


@pytest.mark.parametrize("override", [None, "MATTER_BRIDGE_ZONES", "MATTER_BRIDGE_CONFIG"])
def test_addon_bridge_discovers_zones_only_without_an_operator_override(
    tmp_path: Path, override: str | None,
) -> None:
    bin_dir, pid_dir = _bridge_dirs(tmp_path)
    _node_attrappe(bin_dir, pid_dir)
    _thermoctl_wartet_auf_node(bin_dir, pid_dir)
    zones = '[{"id":7,"name":"Küche"}]'
    path = bin_dir / "thermoctl"
    _make_executable(
        path,
        '#!/bin/sh\nif [ "${1:-}" = matter-zones ]; then\n'
        f'  : > "{pid_dir}/zones-called"\n'
        '  [ -n "$THERMOCTL_DATABASE_URL" ] || exit 2\n'
        f"  printf '%s\\n' '{zones}'\n"
        '  exit 0\nfi\n' + path.read_text(),
    )
    options = tmp_path / "options.json"
    options.write_text("{}")
    result = _run_bridge_entrypoint(
        tmp_path, bin_dir,
        {
            "THERMOCTL_ADDON_OPTIONS_FILE": str(options),
            "THERMOCTL_ADDON_OPTIONS_SCRIPT": str(ENTRYPOINT.with_name("thermoctl_optionen.py")),
            "THERMOCTL_MATTER_BRIDGE": "on",
            **({override: "operator"} if override else {}),
        },
    )
    assert result.returncode == 0, result.stderr
    node_env = (pid_dir / "node-env").read_text()
    if override:
        assert f"{override}=operator" in node_env
        assert not (pid_dir / "zones-called").exists()
    else:
        assert f"MATTER_BRIDGE_ZONES={zones}" in node_env
        assert "THERMOCTL_DATABASE_URL" not in node_env


@pytest.mark.parametrize("zone_command", ["echo '[]'", "echo 'private details' >&2; exit 2"])
def test_addon_bridge_reports_missing_zones_and_leaves_thermoctl_running(
    tmp_path: Path, zone_command: str,
) -> None:
    bin_dir, pid_dir = _bridge_dirs(tmp_path)
    _node_attrappe(bin_dir, pid_dir)
    _make_executable(
        bin_dir / "thermoctl",
        '#!/bin/sh\nif [ "${1:-}" = matter-zones ]; then\n'
        f'  {zone_command}\n'
        '  exit 0\nfi\n'
        'sleep 0.8\necho thermoctl-healthy\n',
    )
    options = tmp_path / "options.json"
    options.write_text("{}")
    result = _run_bridge_entrypoint(
        tmp_path, bin_dir,
        {
            "THERMOCTL_ADDON_OPTIONS_FILE": str(options),
            "THERMOCTL_ADDON_OPTIONS_SCRIPT": str(ENTRYPOINT.with_name("thermoctl_optionen.py")),
            "THERMOCTL_MATTER_BRIDGE": "on",
        },
    )
    assert result.returncode == 0
    assert "thermoctl-healthy" in result.stdout
    assert "Zone anlegen" in result.stderr and "Add-on neu starten" in result.stderr
    assert "private details" not in result.stderr
    assert not (pid_dir / "node-gestartet").exists()


@pytest.mark.parametrize("stop_during_lookup", [False, True])
def test_addon_zone_lookup_runs_alongside_web_and_stops(
    tmp_path: Path, stop_during_lookup: bool,
) -> None:
    bin_dir, pid_dir = _bridge_dirs(tmp_path)
    _node_attrappe(bin_dir, pid_dir)
    _make_executable(
        bin_dir / "thermoctl",
        '#!/bin/sh\nif [ "${1:-}" = matter-zones ]; then\n'
        f'  echo $$ > "{pid_dir}/lookup.pid"\n'
        f'  touch "{pid_dir}/lookup-started"\n'
        '  exec sleep 3600\n'
        'fi\n'
        f'echo $$ > "{pid_dir}/thermoctl.pid"\n'
        f'touch "{pid_dir}/web-ready"\n'
        'exec sleep 3600\n',
    )
    options = tmp_path / "options.json"
    options.write_text("{}")
    proc = subprocess.Popen(  # noqa: S603
        ["/bin/sh", str(ENTRYPOINT)],
        env={
            **_bridge_env(tmp_path, bin_dir, {"THERMOCTL_MATTER_BRIDGE": "on"}),
            "THERMOCTL_ADDON_OPTIONS_FILE": str(options),
            "THERMOCTL_ADDON_OPTIONS_SCRIPT": str(ENTRYPOINT.with_name("thermoctl_optionen.py")),
            "THERMOCTL_MATTER_ZONE_TIMEOUT": "2",
        },
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
    )
    try:
        _wait_for(pid_dir / "lookup-started")
        _wait_for(pid_dir / "web-ready")
        lookup_pid = int((pid_dir / "lookup.pid").read_text())
        assert _alive(lookup_pid), "thermoctl muss starten, solange die Zonenabfrage noch läuft"
        if not stop_during_lookup:
            assert _process_gone(lookup_pid), "timeout muss die hängende Zonenabfrage beenden"
            assert proc.poll() is None
        proc.terminate()
        proc.wait(timeout=FRIST)
        assert proc.returncode == 143
        assert _process_gone(lookup_pid)
        assert not (pid_dir / "node-gestartet").exists()
    finally:
        _reap(proc, pid_dir)


def test_addon_bridge_waits_for_a_slow_zone_lookup(tmp_path: Path) -> None:
    """Auf einem kleinen Rechner braucht der Python-Start neben dem anlaufenden Dienst
    mehrere Sekunden. Das darf die Bridge nicht still ausfallen lassen."""
    bin_dir, pid_dir = _bridge_dirs(tmp_path)
    _node_attrappe(bin_dir, pid_dir)
    _thermoctl_wartet_auf_node(bin_dir, pid_dir)
    path = bin_dir / "thermoctl"
    _make_executable(
        path,
        '#!/bin/sh\nif [ "${1:-}" = matter-zones ]; then\n'
        "  sleep 8\n"
        """  printf '%s\\n' '[{"id":1,"name":"Bad"}]'\n"""
        "  exit 0\nfi\n" + path.read_text(),
    )
    options = tmp_path / "options.json"
    options.write_text("{}")
    result = _run_bridge_entrypoint(
        tmp_path, bin_dir,
        {
            "THERMOCTL_ADDON_OPTIONS_FILE": str(options),
            "THERMOCTL_ADDON_OPTIONS_SCRIPT": str(ENTRYPOINT.with_name("thermoctl_optionen.py")),
            "THERMOCTL_MATTER_BRIDGE": "on",
        },
    )
    assert result.returncode == 0, result.stderr
    assert 'MATTER_BRIDGE_ZONES=[{"id":1,"name":"Bad"}]' in (pid_dir / "node-env").read_text()


@pytest.mark.parametrize("addon", [False, True])
def test_the_bridge_learns_how_it_is_run(tmp_path: Path, addon: bool) -> None:
    """Die Betriebsart steht in der Hardware-Version der Bridge. Der Entrypoint nimmt der
    Bridge alle THERMOCTL_*-Variablen, also bekommt sie die Angabe als eigene Variable."""
    bin_dir, pid_dir = _bridge_dirs(tmp_path)
    _node_attrappe(bin_dir, pid_dir)
    _thermoctl_wartet_auf_node(bin_dir, pid_dir)
    extra = {"THERMOCTL_MATTER_BRIDGE": "on", "MATTER_BRIDGE_RUNTIME": "vom-betreiber"}
    if addon:
        options = tmp_path / "options.json"
        options.write_text("{}")
        extra |= {
            "THERMOCTL_ADDON_OPTIONS_FILE": str(options),
            "THERMOCTL_ADDON_OPTIONS_SCRIPT": str(ENTRYPOINT.with_name("thermoctl_optionen.py")),
            "MATTER_BRIDGE_ZONES": "[]",
        }
    else:
        # Eine von außen gesetzte Markierung ohne Optionsdatei zählt nicht.
        extra["THERMOCTL_ENTRYPOINT_ADDON"] = "1"
    result = _run_bridge_entrypoint(tmp_path, bin_dir, extra)
    assert result.returncode == 0, result.stderr
    expected = "addon" if addon else "docker"
    assert f"MATTER_BRIDGE_RUNTIME={expected}\n" in (pid_dir / "node-env").read_text()


def test_the_image_gives_the_bridge_the_version_from_pyproject() -> None:
    """Die Bridge liest `../pyproject.toml` (im Abbild `/opt/pyproject.toml`): dieselbe Datei
    wie im Repository, damit es für die Versionsnummer nur eine Quelle gibt."""
    dockerfile = (ROOT / "docker" / "Dockerfile").read_text()
    assert "COPY pyproject.toml /opt/pyproject.toml" in dockerfile
