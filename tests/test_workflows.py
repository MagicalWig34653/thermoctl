"""CI noise (card 94D12E76): every workflow cancels superseded runs, draft PRs get no CI, the only
schedule is the nightly full run (three test levels, DCDF05FC) and there are no macOS runners."""

import os
import subprocess
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
WORKFLOWS = sorted((ROOT / ".github/workflows").glob("*.yml"))
PR_WORKFLOWS = ("ci.yml",)
# PR_WORKFLOWS: eine Gruppe je PR, außerhalb eines PR je Lauf (main-Commits behalten ihr Ergebnis).
GRUPPE_PR = "${{ github.workflow }}-${{ github.event.pull_request.number || github.run_id }}"
# nightly.yml: one run at a time. docker.yml is called by ci.yml and needs its own prefix.
GRUPPE_REF = "${{ github.workflow }}-${{ github.ref }}"


def _laden(pfad: Path) -> dict:
    daten = yaml.safe_load(pfad.read_text(encoding="utf-8"))
    # PyYAML liest den Schlüssel `on` als True.
    daten["on"] = daten.pop(True)
    return daten


@pytest.mark.parametrize("pfad", WORKFLOWS, ids=lambda p: p.name)
def test_workflow_hat_concurrency(pfad: Path) -> None:
    daten = _laden(pfad)
    if pfad.name == "rust.yml":
        # Called by ci.yml, whose group covers it; its own group would equal the caller's.
        assert "concurrency" not in daten and "pull_request" not in daten["on"]
        return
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
    if pfad.name == "docker.yml":
        assert concurrency["group"] == "docker-${{ github.ref }}"
        assert concurrency["cancel-in-progress"] is True
        return
    assert concurrency["group"] == (GRUPPE_PR if pfad.name in PR_WORKFLOWS else GRUPPE_REF)
    assert concurrency["cancel-in-progress"] is True


@pytest.mark.parametrize("pfad", WORKFLOWS, ids=lambda p: p.name)
def test_kein_zeitplan_und_kein_macos(pfad: Path) -> None:
    daten = _laden(pfad)
    assert ("schedule" in daten["on"]) == (pfad.name == "nightly.yml")
    for name, job in daten["jobs"].items():
        assert "macos" not in str(job.get("runs-on", "")), f"{pfad.name}:{name}"


def test_every_workflow_with_a_pr_trigger_is_listed() -> None:
    assert {p.name for p in WORKFLOWS if "pull_request" in _laden(p)["on"]} == set(PR_WORKFLOWS)


@pytest.mark.parametrize("name", PR_WORKFLOWS)
def test_ci_laeuft_nicht_doppelt_und_nicht_fuer_entwuerfe(name: str) -> None:
    daten = _laden(ROOT / ".github/workflows" / name)
    # Push nur auf main; Zweige laufen über ihren Pull Request, nicht zweimal.
    assert daten["on"]["push"]["branches"] == ["main"]
    assert "ready_for_review" in daten["on"]["pull_request"]["types"]
    # Every job hangs on `level`, which drafts skip; the gate runs always() and excludes drafts.
    draft = "github.event.pull_request.draft != true"
    assert daten["jobs"]["level"]["if"] == draft
    assert daten["jobs"]["gate"]["if"] == f"always() && {draft}"
    for job_name, job in daten["jobs"].items():
        if job_name not in ("level", "gate"):
            assert "level" in str(job["needs"]), job_name


# A release whose build was stopped has a tag but no image; nobody can be running it.
FAKE_DOCKER = """#!/bin/sh
for ref; do :; done
case "$ref" in
  *:0.2.0) echo "manifest unknown" >&2; exit 1 ;;
  *:0.1.0) exit 0 ;;
esac
echo "denied" >&2
exit 1
"""


def _predecessor_step(tmp_path: Path, tags: list[str]) -> tuple[subprocess.CompletedProcess, str]:
    steps = _laden(ROOT / ".github/workflows/ci.yml")["jobs"]["vorgaenger"]["steps"]
    names = [str(step.get("name") or step.get("uses")) for step in steps]
    index = names.index("Vorgänger-Abbild bestimmen")
    # The registry is asked, so the login has to come first.
    assert index > names.index("docker/login-action@v3")
    git = ["git", "-C", str(tmp_path), "-c", "user.name=t", "-c", "user.email=t@example.invalid"]
    subprocess.run([*git, "init", "-q"], check=True)  # noqa: S603
    for tag in [*tags, ""]:
        subprocess.run([*git, "commit", "-q", "--allow-empty", "-m", "c"], check=True)  # noqa: S603
        if tag:
            subprocess.run([*git, "tag", tag], check=True)  # noqa: S603
    docker = tmp_path / "bin" / "docker"
    docker.parent.mkdir()
    docker.write_text(FAKE_DOCKER)
    docker.chmod(0o755)
    env_file = tmp_path / "github_env"
    env_file.touch()
    env = {
        **os.environ,
        "PATH": f"{docker.parent}{os.pathsep}{os.environ['PATH']}",
        "GITHUB_ENV": str(env_file),
        "GITHUB_REPOSITORY": "Owner/App",
    }
    run = subprocess.run(  # noqa: S603
        ["bash", "-e", "-c", steps[index]["run"]],  # noqa: S607
        cwd=tmp_path, env=env, capture_output=True, text=True,
    )
    return run, env_file.read_text()


def test_predecessor_skips_a_release_without_an_image(tmp_path: Path) -> None:
    run, written = _predecessor_step(tmp_path, ["v0.1.0", "v0.2.0"])
    assert run.returncode == 0, run.stderr
    assert written == "THERMOCTL_N1_ABBILD=ghcr.io/owner/app:0.1.0\n"
    assert "::warning::" in run.stdout and "v0.2.0" in run.stdout


def test_predecessor_fails_on_any_other_registry_error(tmp_path: Path) -> None:
    run, written = _predecessor_step(tmp_path, ["v0.1.0", "v0.3.0"])
    assert run.returncode != 0
    assert written == ""
