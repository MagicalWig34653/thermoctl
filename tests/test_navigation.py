import ast
import importlib
import inspect
import re

from thermoctl.web.navigation import NAVIGATION_ITEMS

_PERMISSION = re.compile(r"^[a-z]+\.[a-z]+$")

# Einträge, deren Endpunkt bewusst ein schwächeres Recht prüft als die Navigation
# verlangt. Die Navigation ist nur Darstellung und darf strenger sein; der Endpunkt ist die
# Sicherheitsgrenze. Beide Verlaufseinträge lesen dieselbe Messreihe (`show_history`), die
# je Zone auf `zone.read` filtert; die Verwaltung zeigt den Eintrag nur Verwaltern.
STRICTER_THAN_ENDPOINT = {
    "/zones/history": "zone.manage",
    "/temperature-history": "zone.read",
}


def _module_functions(module_name: str) -> tuple[dict[str, ast.AST], dict[str, tuple[str, str]]]:
    """Funktionen eines Moduls und dessen Importe aus eigenen Modulen (`Name -> (Modul, Name)`)."""
    tree = ast.parse(inspect.getsource(importlib.import_module(module_name)))
    functions: dict[str, ast.AST] = {
        node.name: node
        for node in tree.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
    }
    imported = {
        alias.asname or alias.name: (node.module, alias.name)
        for node in tree.body
        if isinstance(node, ast.ImportFrom)
        and node.module is not None
        and node.module.startswith("thermoctl.")
        for alias in node.names
    }
    return functions, imported


def _permission_checks(endpoint: str) -> set[str]:
    """Alle Rechtecodes, die der Endpunkt oder die Hilfen seines Moduls nennen.

    Hilfen aus einem anderen eigenen Modul zählen mit, wenn der Endpunkt sie importiert
    (die Sichtbarkeitsprüfung der Räume wird von der Zeitplan-Schnittstelle mitbenutzt).
    """
    module_name, function_name = endpoint.rsplit(".", 1)
    getattr(importlib.import_module(module_name), function_name)  # der Endpunkt muss existieren
    found: set[str] = set()
    pending = [(module_name, function_name)]
    visited: set[tuple[str, str]] = set()
    while pending:
        current = pending.pop()
        if current in visited:
            continue
        visited.add(current)
        module, name = current
        functions, imported = _module_functions(module)
        if name not in functions:
            continue
        for node in ast.walk(functions[name]):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                if _PERMISSION.match(node.value):
                    found.add(node.value)
            elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
                callee = node.func.id
                pending.append(imported.get(callee, (module, callee)))
    return found


def test_navigation_permissions_match_destination_guards() -> None:
    """Changing an endpoint guard without its navigation contract must fail here."""
    for item in NAVIGATION_ITEMS:
        if item.permission is None:
            # Genau ein Eintrag trägt kein Recht: der persönliche Bereich
            # `/account`. Das eigene Passwort zu ändern oder die eigenen anderen
            # Sitzungen zu beenden ist kein privilegierter Vorgang -- ein Recht
            # dafür zu verlangen hieße, dass es Konten gäbe, deren Passwort
            # niemand ändern kann. Der Endpunkt prüft deshalb tatsächlich keins,
            # und dieser Test hätte hier nichts zu vergleichen.
            assert item.path == "/account", item.path
            _permission_checks(item.endpoint)
            continue
        actual = _permission_checks(item.endpoint)
        if STRICTER_THAN_ENDPOINT.get(item.path) == item.permission:
            continue
        assert item.permission in actual, (
            f"{item.path}: navigation requires {item.permission}, but "
            f"{item.endpoint} checks {sorted(actual)}"
        )


def test_every_navigation_endpoint_is_a_ui_api_handler() -> None:
    """Die Navigation verweist auf Endpunkte der Svelte-Oberfläche, nicht auf Alt-Seiten."""
    for item in NAVIGATION_ITEMS:
        assert item.endpoint.startswith("thermoctl.web.ui_api_"), item.endpoint
