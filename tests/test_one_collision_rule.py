"""Was „Datenbank belegt“ heißt, steht an genau einer Stelle (Karte 1D0465F8).

Fehlernummern von MariaDB und die Meldungen/Codes von SQLite gehören in
`domain/administration.py` (`is_collision`). Geprüft wird der Syntaxbaum, damit Kommentare
und Docstrings die Nummern weiter nennen dürfen.
"""

import ast
from pathlib import Path

import thermoctl

PACKAGE = Path(thermoctl.__file__).parent
HOME = PACKAGE / "domain" / "administration.py"
NUMBERS = {1020, 1062, 1205, 1213, 1305, 1451, 1452}
MESSAGES = ("database is locked", "database table is locked")
# Nicht jeder SQLite-Code: eine beschädigte Datei (`SQLITE_CORRUPT`) ist eine andere Frage.
SQLITE_NAMES = ("SQLITE_BUSY", "SQLITE_LOCKED", "SQLITE_CONSTRAINT")


def _error_code_uses(path: Path) -> list[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    docstrings = {
        id(node.value) for node in ast.walk(tree)
        if isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant)
    }
    found = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and id(node) not in docstrings:
            value = node.value
            if (type(value) is int and value in NUMBERS) or (
                isinstance(value, str) and any(text in value.lower() for text in MESSAGES)
            ):
                found.append(f"{path.relative_to(PACKAGE)}:{node.lineno} {value!r}")
        elif isinstance(node, ast.Attribute) and node.attr.startswith(SQLITE_NAMES):
            found.append(f"{path.relative_to(PACKAGE)}:{node.lineno} {node.attr}")
    return found


def test_database_error_codes_are_named_in_one_place_only() -> None:
    assert _error_code_uses(HOME), "der Test findet die Codes an ihrer Heimat nicht"
    elsewhere = [
        use
        for path in sorted(PACKAGE.rglob("*.py"))
        if path != HOME
        for use in _error_code_uses(path)
    ]
    assert elsewhere == []
