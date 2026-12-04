"""Release-Wächter: Jede Freigabe trägt einen eigenen Alembic-head.

Die Rückfallbasis (``ROLLBACK_BASE_REVISION``) erkennt eine Freigabe nur an ihrer
Schema-Revision. Teilt eine Freigabe den head mit ihrer Vorgängerin, gilt ein Sprung
über sie hinweg als Upgrade ab der Basis und vermerkt einen Rückfall, den
Expand/Contract nicht deckt. Der Wächter in docker.yml hält einen solchen Tag auf.
"""

from pathlib import Path

import pytest
import yaml
from alembic.config import Config
from alembic.script import ScriptDirectory

from tools import freigabe_pruefung

WURZEL = Path(__file__).resolve().parent.parent


def _migrationen(tmp_path: Path, revisionen: dict[str, str | None]) -> Path:
    versionen = tmp_path / "migrations" / "versions"
    versionen.mkdir(parents=True)
    for revision, vorgaenger in revisionen.items():
        (versionen / f"{revision}.py").write_text(
            f"revision = {revision!r}\ndown_revision = {vorgaenger!r}\n", encoding="utf-8"
        )
    return versionen.parent


def test_release_without_own_migration_is_stopped(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    migrationen = _migrationen(tmp_path, {"aaa111": None, "bbb222": "aaa111"})

    assert freigabe_pruefung.pruefen(migrationen, basis="bbb222") == 1
    ausgabe = capsys.readouterr().out
    assert "keine eigene Migration" in ausgabe
    assert "leere Markierungsmigration" in ausgabe
    assert "bbb222" in ausgabe


def test_release_with_own_migration_passes(tmp_path: Path) -> None:
    migrationen = _migrationen(tmp_path, {"aaa111": None, "bbb222": "aaa111"})

    assert freigabe_pruefung.pruefen(migrationen, basis="aaa111") == 0


def test_multiple_heads_are_stopped(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    migrationen = _migrationen(
        tmp_path, {"aaa111": None, "bbb222": "aaa111", "ccc333": "aaa111"}
    )

    assert freigabe_pruefung.pruefen(migrationen, basis="aaa111") == 1
    ausgabe = capsys.readouterr().out
    assert "genau ein Alembic-head" in ausgabe
    assert "bbb222" in ausgabe and "ccc333" in ausgabe


def test_main_checks_this_history_against_the_rollback_base(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    (kopf,) = ScriptDirectory.from_config(Config(str(WURZEL / "alembic.ini"))).get_heads()

    monkeypatch.setattr(freigabe_pruefung, "ROLLBACK_BASE_REVISION", kopf)
    assert freigabe_pruefung.main() == 1
    monkeypatch.setattr(freigabe_pruefung, "ROLLBACK_BASE_REVISION", "000000000000")
    assert freigabe_pruefung.main() == 0


def test_docker_workflow_runs_the_guard_on_tags_before_building() -> None:
    inhalt = yaml.safe_load(
        (WURZEL / ".github" / "workflows" / "docker.yml").read_text(encoding="utf-8")
    )
    schritte = inhalt["jobs"]["bauen"]["steps"]
    waechter = [
        i for i, schritt in enumerate(schritte)
        if "tools.freigabe_pruefung" in schritt.get("run", "")
    ]
    assert len(waechter) == 1, "Wächterschritt fehlt in docker.yml"
    (index,) = waechter
    assert "startsWith(github.ref, 'refs/tags/v')" in schritte[index].get("if", "")
    docker_schritte = [
        i for i, schritt in enumerate(schritte)
        if str(schritt.get("uses", "")).startswith("docker/")
    ]
    assert docker_schritte and index < min(docker_schritte), (
        "Der Wächter muss vor jedem Bau und Push laufen"
    )
