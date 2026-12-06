"""Regelweg ohne Kopien: jede Menge/Abfrage steht genau einmal, in der Domäne.

Die Not- und Verdrahtungsmengen sowie die Stellglied-Profilabfrage waren in
`services/publishing.py`, `services/control_probe.py` und `services/shadow_run.py`
von Hand parallel gepflegt. Weicht eine Kopie ab, entscheidet der Regelweg anders als
die Stellprobe oder die Schattenrechnung. Dieser Test hält die Definitionen fest.
"""

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / "thermoctl"

# Namen (auch frühere private Schreibweisen) -> einzige erlaubte Definitionsdatei.
SINGLE = {
    "zone_actuator_profiles": "domain/zone_settings.py",
    "_pi_actuator_profiles": None,
    "WIRED_INTEGRATIONS": "domain/switch_commands.py",
    "_WIRED_INTEGRATIONS": None,
    "EMERGENCY_STAGES": "domain/emergency_operation.py",
    "_EMERGENCY_STAGES": None,
    "previous_state": "services/shadow_run.py",
    "_previous_state": None,
}


def _definitions() -> dict[str, list[str]]:
    found: dict[str, list[str]] = {name: [] for name in SINGLE}
    for path in ROOT.rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in tree.body:
            names: list[str] = []
            if isinstance(node, ast.FunctionDef):
                names = [node.name]
            elif isinstance(node, ast.Assign):
                names = [t.id for t in node.targets if isinstance(t, ast.Name)]
            elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
                names = [node.target.id]
            elif isinstance(node, ast.ImportFrom):
                # `import x as _name` ist ebenfalls eine zweite Bindung.
                names = [a.asname for a in node.names if a.asname]
            for name in names:
                if name in found:
                    found[name].append(path.relative_to(ROOT).as_posix())
    return found


def test_each_rule_path_name_is_defined_exactly_once_in_its_home() -> None:
    found = _definitions()
    problems = []
    for name, home in SINGLE.items():
        expected = [home] if home else []
        if found[name] != expected:
            problems.append(f"{name}: gefunden in {found[name]}, erwartet {expected}")
    assert not problems, "\n".join(problems)


def test_no_second_literal_copy_of_the_wired_set_or_the_emergency_stages() -> None:
    """Eine Kopie unter neuem Namen fängt der Namenstest nicht; der Inhalt schon."""
    offenders = []
    for path in ROOT.rglob("*.py"):
        rel = path.relative_to(ROOT).as_posix()
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Set) and {
                getattr(e, "value", None) for e in node.elts
            } == {"zigbee2mqtt", "meross"}:
                if rel != "domain/switch_commands.py":
                    offenders.append(f"{rel}:{node.lineno}: Verdrahtungsmenge")
            if isinstance(node, ast.Set) and {
                getattr(e, "id", None) for e in node.elts
            } == {"STAGE_NOTBETRIEB", "STAGE_RUECKKEHRPRUEFUNG"}:
                if rel != "domain/emergency_operation.py":
                    offenders.append(f"{rel}:{node.lineno}: Notstufenmenge")
    assert not offenders, "\n".join(offenders)
