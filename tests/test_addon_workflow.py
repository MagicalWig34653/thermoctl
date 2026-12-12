"""Ohne ADDON_TOKEN darf „Add-on mitziehen“ nicht grün enden: Ein Release ist erst fertig,
wenn das Add-on dieselbe Version hat."""

import os
import subprocess
from pathlib import Path

import pytest
import yaml

_WORKFLOW = Path(__file__).parent.parent / ".github" / "workflows" / "addon.yml"


def _token_schritt(tmp_path: Path, token: str, trocken: str) -> tuple[int, str, str, str]:
    """Führt das Skript des Schritts „Token vorhanden?“ wie GitHub Actions aus."""
    schritte = yaml.safe_load(_WORKFLOW.read_text(encoding="utf-8"))["jobs"]["nachziehen"]["steps"]
    skript = next(s["run"] for s in schritte if s.get("id") == "token")
    ausgabe, bericht = tmp_path / "output", tmp_path / "summary"
    ausgabe.touch()
    bericht.touch()
    lauf = subprocess.run(  # noqa: S603 -- Skript aus dem eigenen Workflow
        ["bash", "-e", "-c", skript],  # noqa: S607
        env={
            "PATH": os.environ["PATH"],
            "ADDON_TOKEN": token,
            "TROCKEN": trocken,
            "TAG": "v0.33.0",
            "GITHUB_OUTPUT": str(ausgabe),
            "GITHUB_STEP_SUMMARY": str(bericht),
        },
        capture_output=True,
        text=True,
        check=False,
    )
    return lauf.returncode, lauf.stdout, ausgabe.read_text(), bericht.read_text()


def test_ohne_token_wird_der_lauf_rot_mit_anweisung(tmp_path: Path) -> None:
    code, log, _, bericht = _token_schritt(tmp_path, token="", trocken="false")
    assert code != 0
    assert "::error " in log
    assert "addon_nachziehen" in bericht and "v0.33.0" in bericht
    assert "ADDON_TOKEN" in bericht


@pytest.mark.parametrize(
    ("token", "trocken", "da"), [("x", "false", "true"), ("", "true", "false")]
)
def test_mit_token_oder_trocken_laeuft_es_weiter(
    tmp_path: Path, token: str, trocken: str, da: str
) -> None:
    code, _, ausgabe, _ = _token_schritt(tmp_path, token=token, trocken=trocken)
    assert code == 0
    assert ausgabe.strip() == f"da={da}"


def test_trockenlauf_oeffnet_keinen_pull_request() -> None:
    schritte = yaml.safe_load(_WORKFLOW.read_text(encoding="utf-8"))["jobs"]["nachziehen"]["steps"]
    schritt = next(s for s in schritte if "gh pr create" in s.get("run", ""))
    assert schritt["if"] == "steps.tag.outputs.trocken != 'true'"
