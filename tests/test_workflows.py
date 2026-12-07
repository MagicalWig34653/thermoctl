"""CI-Lärm (Karte 94D12E76): Jeder Workflow bricht überholte Läufe ab, Entwurfs-PRs
bekommen keine volle CI, und es gibt keine Zeitpläne und keine macOS-Runner."""

from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
WORKFLOWS = sorted((ROOT / ".github/workflows").glob("*.yml"))
# ci.yml: eine Gruppe je PR, außerhalb eines PR je Lauf (main-Commits behalten ihr Ergebnis).
GRUPPE_PR = "${{ github.workflow }}-${{ github.event.pull_request.number || github.run_id }}"
# docker.yml läuft nur auf main und Tags: ein neuerer main-Bau ersetzt den älteren.
GRUPPE_REF = "${{ github.workflow }}-${{ github.ref }}"


def _laden(pfad: Path) -> dict:
    daten = yaml.safe_load(pfad.read_text(encoding="utf-8"))
    # PyYAML liest den Schlüssel `on` als True.
    daten["on"] = daten.pop(True)
    return daten


@pytest.mark.parametrize("pfad", WORKFLOWS, ids=lambda p: p.name)
def test_workflow_hat_concurrency(pfad: Path) -> None:
    daten = _laden(pfad)
    concurrency = daten.get("concurrency")
    assert isinstance(concurrency, dict), f"{pfad.name}: concurrency fehlt"
    if pfad.name == "pages.yml":
        # Ein laufendes Pages-Veröffentlichen abzubrechen kann die Seite halb
        # ausgerollt zurücklassen; dort bleibt es bei einer Warteschlange.
        assert concurrency["cancel-in-progress"] is False
        return
    if pfad.name == "addon.yml":
        # Ein Abbruch mitten im Anlegen des Add-on-Pull-Requests ließe einen halb
        # gepushten Zweig zurück; je Freigabe-Tag eine eigene Gruppe, Warteschlange.
        assert concurrency["cancel-in-progress"] is False
        assert "head_branch" in concurrency["group"] and "inputs.tag" in concurrency["group"]
        return
    assert concurrency["group"] == (GRUPPE_PR if pfad.name == "ci.yml" else GRUPPE_REF)
    assert concurrency["cancel-in-progress"] is True


@pytest.mark.parametrize("pfad", WORKFLOWS, ids=lambda p: p.name)
def test_kein_zeitplan_und_kein_macos(pfad: Path) -> None:
    daten = _laden(pfad)
    assert "schedule" not in daten["on"]
    for name, job in daten["jobs"].items():
        assert "macos" not in str(job.get("runs-on", "")), f"{pfad.name}:{name}"


def test_ci_laeuft_nicht_doppelt_und_nicht_fuer_entwuerfe() -> None:
    daten = _laden(ROOT / ".github/workflows/ci.yml")
    # Push nur auf main; Zweige laufen über ihren Pull Request, nicht zweimal.
    assert daten["on"]["push"]["branches"] == ["main"]
    assert "ready_for_review" in daten["on"]["pull_request"]["types"]
    for name, job in daten["jobs"].items():
        assert job.get("if") == "github.event.pull_request.draft != true", name
