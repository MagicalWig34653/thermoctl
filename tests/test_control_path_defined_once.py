"""Regelweg-Konstanten und -Helfer stehen genau einmal in der Domäne (Pflegekarte 7D71550E).

Kopien liefen unbemerkt auseinander (zwei `_EMERGENCY_STAGES`, zwei `_WIRED_INTEGRATIONS`,
zwei Aktorprofil-Funktionen). Der Test liest den Quelltext, nicht die Laufzeit: eine
neu angelegte Kopie fällt auf, auch wenn sie zufällig denselben Wert hat.
"""

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent / "thermoctl"


def _definitions(name_matches: set[str]) -> list[str]:
    found: list[str] = []
    for path in sorted(ROOT.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in tree.body:
            names: list[str] = []
            if isinstance(node, ast.Assign):
                names = [t.id for t in node.targets if isinstance(t, ast.Name)]
            elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
                names = [node.target.id]
            elif isinstance(node, ast.FunctionDef):
                names = [node.name]
            found += [f"{path.relative_to(ROOT)}:{n}" for n in names if n in name_matches]
    return found


def test_wired_integrations_defined_once_in_domain() -> None:
    found = _definitions({"_WIRED_INTEGRATIONS", "WIRED_INTEGRATIONS"})
    assert found == ["domain/switch_commands.py:WIRED_INTEGRATIONS"], found


def test_emergency_stages_defined_once_in_domain() -> None:
    found = _definitions({"_EMERGENCY_STAGES", "EMERGENCY_STAGES"})
    assert found == ["domain/emergency_operation.py:EMERGENCY_STAGES"], found


def test_actuator_profiles_defined_once_in_domain() -> None:
    found = _definitions({"_pi_actuator_profiles", "zone_actuator_profiles"})
    assert found == ["domain/zone_settings.py:zone_actuator_profiles"], found


def test_previous_state_is_public() -> None:
    assert _definitions({"_previous_state"}) == []
    assert _definitions({"previous_state"}) == ["services/shadow_run.py:previous_state"]
