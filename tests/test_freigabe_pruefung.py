"""Release-Wächter: Jede Freigabe trägt einen eigenen Alembic-head, und die Basis stimmt.

Die Rückfallbasis (``ROLLBACK_BASE_REVISION``) erkennt eine Freigabe nur an ihrer
Schema-Revision. Teilt eine Freigabe den head mit ihrer Vorgängerin, gilt ein Sprung
über sie hinweg als Upgrade ab der Basis und vermerkt einen Rückfall, den
Expand/Contract nicht deckt. Ist die Basis veraltet (nach der vorigen Freigabe nicht
nachgezogen), sähe ein Vergleich nur gegen sie eine solche Freigabe als eigenständig an.
Der Wächter in docker.yml bestimmt deshalb den head des vorigen Tags selbst aus git.
"""

import subprocess
from pathlib import Path

import pytest
import yaml

from thermoctl.db.schema_state import ROLLBACK_BASE_REVISION
from tools import freigabe_pruefung

WURZEL = Path(__file__).resolve().parent.parent


def _git(repo: Path, *argumente: str) -> None:
    subprocess.run(  # noqa: S603 -- fester Befehl, kein Fremdeingang
        [  # noqa: S607 -- git aus PATH
            "git", "-C", str(repo),
            "-c", "user.name=Test", "-c", "user.email=test@example.invalid",
            "-c", "commit.gpgsign=false", "-c", "tag.gpgsign=false",
            *argumente,
        ],
        check=True, capture_output=True,
    )


def _repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    (repo / "migrations" / "versions").mkdir(parents=True)
    _git(repo, "init", "-q")
    return repo


def _stand(
    repo: Path,
    revisionen: dict[str, str | tuple[str, ...] | None],
    tag: str | None = None,
    version: str | None = None,
) -> None:
    """Legt die Migrationen an, committet und setzt optional einen Tag."""
    (repo / "thermoctl").mkdir(exist_ok=True)
    (repo / "thermoctl" / "__init__.py").write_text(
        f'__version__ = "{version or (tag or "v0.0.0")[1:]}"\n', encoding="utf-8"
    )
    for revision, vorgaenger in revisionen.items():
        (repo / "migrations" / "versions" / f"{revision}.py").write_text(
            f"revision = {revision!r}\ndown_revision = {vorgaenger!r}\n", encoding="utf-8"
        )
    (repo / "zaehler.txt").write_text(
        str(len(list(repo.glob("migrations/versions/*.py")))) + (tag or ""),
        encoding="utf-8",
    )
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", tag or "stand")
    if tag:
        _git(repo, "tag", tag)


def _freigaben(tmp_path: Path, eigene_migration: bool) -> Path:
    """v0.1.0 auf aaa111, v0.2.0 auf bbb222, dann der neue Stand mit eigenem Tag v0.3.0."""
    repo = _repo(tmp_path)
    _stand(repo, {"aaa111": None}, tag="v0.1.0")
    _stand(repo, {"bbb222": "aaa111"}, tag="v0.2.0")
    _stand(repo, {"ccc333": "bbb222"} if eigene_migration else {}, tag="v0.3.0")
    return repo


def test_release_with_own_migration_and_current_base_passes(tmp_path: Path) -> None:
    repo = _freigaben(tmp_path, eigene_migration=True)

    assert freigabe_pruefung.pruefen(repo, basis="bbb222") == 0


def test_release_without_own_migration_is_stopped(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    repo = _freigaben(tmp_path, eigene_migration=False)

    assert freigabe_pruefung.pruefen(repo, basis="bbb222") == 1
    ausgabe = capsys.readouterr().out
    assert "keine eigene Migration" in ausgabe
    assert "leere Markierungsmigration" in ausgabe
    assert "v0.2.0" in ausgabe and "bbb222" in ausgabe


def test_stale_base_is_stopped_even_without_own_migration(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Der Fall aus dem Kreuzreview: Basis auf head(vX−2), vX ohne Migration."""
    repo = _freigaben(tmp_path, eigene_migration=False)

    assert freigabe_pruefung.pruefen(repo, basis="aaa111") == 1
    ausgabe = capsys.readouterr().out
    assert "Rückfallbasis veraltet" in ausgabe
    assert "ROLLBACK_BASE_REVISION in thermoctl/db/schema_state.py auf bbb222 setzen" in ausgabe
    assert "keine eigene Migration" in ausgabe


def test_stale_base_is_stopped_with_own_migration(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    repo = _freigaben(tmp_path, eigene_migration=True)

    assert freigabe_pruefung.pruefen(repo, basis="aaa111") == 1
    ausgabe = capsys.readouterr().out
    assert "Rückfallbasis veraltet" in ausgabe
    assert "keine eigene Migration" not in ausgabe


def test_tag_that_the_application_does_not_report_is_stopped(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Der Fall v0.35.0: getaggt, aber das Abbild meldet noch 0.34.0."""
    repo = _repo(tmp_path)
    _stand(repo, {"aaa111": None}, tag="v0.34.0")
    _stand(repo, {"bbb222": "aaa111"}, tag="v0.35.0", version="0.34.0")

    assert freigabe_pruefung.pruefen(repo, basis="aaa111") == 1
    ausgabe = capsys.readouterr().out
    assert "v0.35.0" in ausgabe and '__version__ = "0.34.0"' in ausgabe
    assert "pyproject.toml" in ausgabe and "CHANGELOG.md" in ausgabe


def test_without_previous_release_tag_it_stops(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    repo = _repo(tmp_path)
    _stand(repo, {"aaa111": None})
    _stand(repo, {"bbb222": "aaa111"}, tag="v0.1.0")

    assert freigabe_pruefung.pruefen(repo, basis="aaa111") == 1
    assert "kein voriger Freigabe-Tag" in capsys.readouterr().out


def test_tag_on_head_itself_is_not_the_previous_release(tmp_path: Path) -> None:
    repo = _freigaben(tmp_path, eigene_migration=True)

    assert freigabe_pruefung.voriger_tag(repo) == "v0.2.0"


def test_heads_of_a_tag_are_read_from_git_without_checkout(tmp_path: Path) -> None:
    repo = _freigaben(tmp_path, eigene_migration=True)

    assert freigabe_pruefung.kopfe_von_tag(repo, "v0.1.0") == ["aaa111"]
    assert freigabe_pruefung.kopfe_von_tag(repo, "v0.2.0") == ["bbb222"]


def test_multiple_heads_are_stopped(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    repo = _repo(tmp_path)
    _stand(repo, {"aaa111": None}, tag="v0.1.0")
    _stand(repo, {"bbb222": "aaa111", "ccc333": "aaa111"}, tag="v0.2.0")

    assert freigabe_pruefung.pruefen(repo, basis="aaa111") == 1
    ausgabe = capsys.readouterr().out
    assert "genau ein Alembic-head" in ausgabe
    assert "bbb222" in ausgabe and "ccc333" in ausgabe


def test_multiple_heads_in_previous_release_are_stopped(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    repo = _repo(tmp_path)
    _stand(repo, {"aaa111": None, "bbb222": "aaa111", "ccc333": "aaa111"}, tag="v0.1.0")
    _stand(repo, {"ddd444": ("bbb222", "ccc333")}, tag="v0.2.0")

    assert freigabe_pruefung.pruefen(repo, basis="bbb222") == 1
    ausgabe = capsys.readouterr().out
    assert "v0.1.0" in ausgabe and "genau ein Alembic-head" in ausgabe


@pytest.mark.skipif(
    not freigabe_pruefung.voriger_tag(WURZEL),
    reason="Kein Freigabe-Tag lokal (flacher Checkout ohne Tags); "
    "der Basisabgleich lässt sich dann nicht gegen das echte Repository prüfen.",
)
def test_rollback_base_is_the_head_of_the_previous_release_tag() -> None:
    tag = freigabe_pruefung.voriger_tag(WURZEL)
    assert tag is not None
    assert freigabe_pruefung.kopfe_von_tag(WURZEL, tag) == [ROLLBACK_BASE_REVISION]


@pytest.mark.skipif(
    not freigabe_pruefung._git_ausgabe(WURZEL, "tag", "-l", "v0.29.0"),
    reason="Tag v0.29.0 nicht lokal vorhanden (flacher Checkout ohne Tags).",
)
def test_head_of_v0_29_0_is_read_from_git() -> None:
    assert freigabe_pruefung.kopfe_von_tag(WURZEL, "v0.29.0") == ["5b71f2d0c9e4"]


def test_docker_workflow_runs_the_guard_on_tags_before_building() -> None:
    inhalt = yaml.safe_load(
        (WURZEL / ".github" / "workflows" / "docker.yml").read_text(encoding="utf-8")
    )
    schritte = inhalt["jobs"]["bauen"]["steps"]
    checkout = [
        schritt for schritt in schritte
        if str(schritt.get("uses", "")).startswith("actions/checkout")
    ]
    assert len(checkout) == 1
    assert checkout[0].get("with", {}).get("fetch-depth") == 0, (
        "Der Wächter braucht Verlauf und Tags, um den vorigen Freigabe-Tag zu finden"
    )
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
