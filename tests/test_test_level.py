"""Tests for the selection of the three test levels (tools/test_level.py)."""

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
import yaml

from tools import test_level as tl

ROOT = Path(__file__).resolve().parents[1]

RISK = {
    "heating: control decision": "thermoctl/domain/control_decision.py",
    "heating: PI": "thermoctl/domain/pi_control.py",
    "heating: control loop": "thermoctl/services/shadow_run.py",
    "heating: switching": "thermoctl/integrations/actuators.py",
    "heating: history used for emergency operation": "thermoctl/domain/statistics.py",
    "heating: screen": "frontend/src/lib/components/rooms/RoomCard.svelte",
    "heating: kiosk": "frontend/src/lib/kiosk/logic.ts",
    "heating: matter bridge": "matter-bridge/control.mjs",
    "heating: Rust port": "rust/crates/control/src/lib.rs",
    "login": "thermoctl/auth/dependencies.py",
    "login screen": "frontend/src/lib/views/LoginView.svelte",
    "rights": "thermoctl/domain/authz.py",
    "secrets": "thermoctl/domain/credentials/__init__.py",
    "migration": "migrations/versions/abc_new.py",
    "database": "thermoctl/db/engine.py",
    "delete": "thermoctl/services/retention.py",
    "mail": "thermoctl/integrations/notification.py",
    "update": "thermoctl/services/gateway_health.py",
    "deploy": "docker/compose.beispiel.yml",
    "installation": "docker/entrypoint.sh",
    "gateway rights": "docs/gateway-mosquitto.acl",
    "CI file": ".github/workflows/ci.yml",
    "test tool": "tools/test_level.py",
    "test fixture": "tests/conftest.py",
    "test of the selection": "tests/test_test_level.py",
    "heating test": "tests/test_control_decision.py",
    "dependency": "pyproject.toml",
    "web dependency": "frontend/package-lock.json",
    "site dependency": "site/package.json",
    "shared core": "frontend/src/lib/api.ts",
    "shared component": "frontend/src/lib/components/ui/button/button.svelte",
    "licence list": "rust/LICENCES.md",
    "unknown file": "somewhere/new.thing",
}


@pytest.mark.parametrize("path", RISK.values(), ids=RISK.keys())
def test_every_risk_area_is_full(path: str) -> None:
    got = tl.select([path])
    assert got["level"] == "full"
    assert got["databases"] == ["sqlite", "mariadb"]
    assert got["platforms"] == ["linux/amd64", "linux/arm64"]
    assert got["tests"] == ""


def test_docs_only() -> None:
    paths = ["README.md", "docs/STATUS.md", "docs/bilder/a.png", "matter-bridge/README.md"]
    assert tl.select(paths)["level"] == "docs"


def test_small_python_area_runs_its_tests_on_one_database() -> None:
    got = tl.select(["thermoctl/domain/glossary.py", "docs/STATUS.md"])
    assert got["level"] == "small"
    assert got["databases"] == ["sqlite"] and got["platforms"] == ["linux/amd64"]
    tests = str(got["tests"]).split()
    assert "tests/test_glossary.py" in tests and set(tl.BASE) <= set(tests)
    assert "tests/test_docs_current.py" in tests
    assert "tests/test_control_decision.py" not in tests
    assert got["browser"] == ""


def test_small_frontend_change_runs_the_browser_tests() -> None:
    got = tl.select(["frontend/src/styles/history.css", "frontend/tests/history-zoom.test.ts"])
    assert got["level"] == "small"
    assert set(str(got["browser"]).split()) == set(tl.BROWSER)
    assert "tests/test_spa_views.py" in str(got["tests"]).split()


def test_changed_browser_test_runs_itself() -> None:
    got = tl.select(["browser_tests/test_kiosk.py"])
    assert (got["level"], got["browser"]) == ("small", "browser_tests/test_kiosk.py")


def test_full_run_includes_the_room_page_step_test() -> None:
    """Plus/Minus on the room page changes heating (D97A8012)."""
    got = tl.select(["thermoctl/domain/modes.py"])
    assert got["level"] == "full"
    assert "browser_tests/test_room_mode_setpoints.py" in str(got["browser"]).split()


def test_one_risky_file_makes_the_whole_change_full() -> None:
    assert tl.select(["README.md", "thermoctl/domain/zones.py"])["level"] == "full"


def test_forced_and_unreadable_changes_are_full() -> None:
    assert tl.select(["README.md"], force=True)["level"] == "full"
    assert tl.select([])["level"] == "full"


def test_every_listed_test_file_exists() -> None:
    names = [*tl.FRONTEND_TESTS, *(n for _, group in tl.PYTHON_AREAS for n in group)]
    files = [*tl.BASE, *tl.DOC_TESTS, *tl.BROWSER, *(f"tests/{n}.py" for n in names)]
    assert [f for f in files if not (ROOT / f).is_file()] == []


def test_workflow_has_every_job_the_gate_waits_for() -> None:
    jobs = yaml.safe_load((ROOT / ".github/workflows" / tl.WORKFLOW).read_text())["jobs"]
    assert set(jobs["gate"]["needs"]) == set(tl.JOBS) == set(jobs) - {"gate"}
    assert jobs["gate"]["name"].startswith("test-scope (${{")


def _needs(level: str, event: str = "pull_request", ref: str = "", **results: str) -> dict:
    needs: dict = {job: {"result": "skipped", "outputs": {}} for job in tl.JOBS}
    for job in tl.expected(level, event, ref):
        needs[job] = {"result": "success", "outputs": {}}
    needs["level"]["outputs"] = {"level": level}
    needs.update({job.replace("_", "-"): {"result": r} for job, r in results.items()})
    return needs


@pytest.mark.parametrize("level", ["docs", "small", "full"])
def test_skipped_on_purpose_is_green(level: str) -> None:
    assert tl.gate(_needs(level)) == []


@pytest.mark.parametrize("result", ["failure", "cancelled", "skipped"])
def test_an_expected_job_must_succeed(result: str) -> None:
    assert len(tl.gate(_needs("small", pruefen=result))) == 1
    assert len(tl.gate(_needs("full", rust=result))) == 1


def test_a_failed_extra_job_is_not_green() -> None:
    assert tl.gate(_needs("docs", pruefen="failure"))


def test_main_and_tag_pushes_need_the_image() -> None:
    for ref in ("refs/heads/main", "refs/tags/v1.2.3"):
        assert "image" in tl.expected("full", "push", ref)
    assert "image" not in tl.expected("full", "pull_request", "")
    assert tl.gate(_needs("small", "push", "refs/heads/main", image="skipped"),
                   "push", "refs/heads/main")


RUNS = f"actions/workflows/{tl.WORKFLOW}/runs?event=pull_request&status=success&per_page=50"


def _green_run(level: str = "full", **change: object) -> str:
    now = datetime(2027, 1, 2, 12, tzinfo=UTC)
    fact: dict = {"tree": "tree", "repo": {"full_name": "o/r"}, "hours": 1,
                  "status": "ahead", "files": ["thermoctl/app.py"], "job": "test-scope (full)",
                  "conclusion": "success"}
    fact.update(change)
    answers = {
        RUNS: {"workflow_runs": [{
            "id": 7, "html_url": "https://example.org/7", "head_sha": "head",
            "head_commit": {"tree_id": fact["tree"]}, "head_repository": fact["repo"],
            "updated_at": (now - timedelta(hours=fact["hours"])).isoformat(),
        }]},
        "compare/before...head": {"status": fact["status"],
                                  "files": [{"filename": name} for name in fact["files"]]},
        "actions/runs/7/jobs?per_page=100": {
            "jobs": [{"name": fact["job"], "conclusion": fact["conclusion"]}]},
    }
    return tl.green_run(answers.__getitem__, level, "before", "tree", "o/r", now)


def test_the_green_pull_request_run_of_the_same_files_counts() -> None:
    assert _green_run() == _green_run("small") == "https://example.org/7"
    assert _green_run("small", job="test-scope (small)") == "https://example.org/7"


@pytest.mark.parametrize("change", [
    {"tree": "other"}, {"repo": {"full_name": "fork/r"}}, {"repo": None}, {"hours": 25},
    {"status": "diverged"}, {"files": ["rust/Cargo.lock"]},
    {"files": ["thermoctl/app.py", "pyproject.toml"]},
    {"files": [str(number) for number in range(300)]}, {"conclusion": "failure"},
    {"job": "test-scope (small)"}, {"job": "pruefen (sqlite)"},
])
def test_anything_unclear_about_the_earlier_run_tests_again(change: dict) -> None:
    assert _green_run(**change) == ""


def test_a_reused_result_still_needs_the_predecessor_check_and_the_image() -> None:
    main = ("push", "refs/heads/main")
    assert tl.expected("full", *main, reused=True) == ["level", "docs", "vorgaenger", "image"]
    needs = {job: {"result": "skipped", "outputs": {}} for job in tl.JOBS}
    for job in tl.expected("full", *main, reused=True):
        needs[job] = {"result": "success", "outputs": {}}
    needs["level"]["outputs"] = {"level": "full", "reused": "https://example.org/7"}
    assert tl.gate(needs, *main) == []
    for job in ("vorgaenger", "image"):
        assert tl.gate({**needs, job: {"result": "skipped"}}, *main)
    # Without a named run the same results are red.
    needs["level"]["outputs"] = {"level": "full", "reused": ""}
    assert tl.gate(needs, *main)


def test_only_the_repeated_jobs_ask_for_the_earlier_run() -> None:
    jobs = yaml.safe_load((ROOT / ".github/workflows/ci.yml").read_text())["jobs"]
    asking = {name for name, job in jobs.items() if "outputs.reused" in str(job.get("if", ""))}
    full = set(tl.expected("full", "push", "refs/heads/main"))
    assert asking == full - set(tl.expected("full", "push", "refs/heads/main", reused=True))


def test_failed_selection_is_not_green() -> None:
    needs = _needs("small")
    needs["level"] = {"result": "failure", "outputs": {}}
    assert tl.gate(needs)


def test_latest_only_after_a_full_run() -> None:
    docker = (ROOT / ".github/workflows/docker.yml").read_text()
    assert "value=latest,enable=${{ startsWith(github.ref, 'refs/tags/v') && " \
           "inputs.level == 'full' }}" in docker
    ci = yaml.safe_load((ROOT / ".github/workflows/ci.yml").read_text())["jobs"]["image"]
    assert ci["uses"] == "./.github/workflows/docker.yml"
    assert ci["with"]["level"] == "${{ needs.level.outputs.level }}"
    assert "!contains(needs.*.result, 'failure')" in ci["if"]
    assert "!contains(needs.*.result, 'cancelled')" in ci["if"]


def test_docs_check_finds_broken_links_and_credentials(tmp_path: Path) -> None:
    (tmp_path / "there.md").write_text("x")
    good = tmp_path / "good.md"
    good.write_text("[a](there.md#x) [b](https://example.org/) `[c](missing.md)`")
    bad = tmp_path / "bad.md"
    bad.write_text("[d](missing.md)\nghp_" + "a" * 36)
    assert tl.check_docs([good]) == []
    assert len(tl.check_docs([bad])) == 2


def test_the_tracked_docs_pass_the_check() -> None:
    assert tl.main(["docs"]) == 0


def test_a_push_smokes_the_images_once_in_the_publishing_job() -> None:
    assert "docker-build" in tl.expected("full", "pull_request", "")
    push = tl.expected("full", "push", "refs/heads/main")
    assert "image" in push and "docker-build" not in push
    ci = yaml.safe_load((ROOT / ".github/workflows/ci.yml").read_text())["jobs"]
    assert "github.event_name != 'push'" in ci["docker-build"]["if"]
    docker = yaml.safe_load((ROOT / ".github/workflows/docker.yml").read_text())["jobs"]
    steps = [str(step.get("run", "")) for step in docker["bauen"]["steps"]]
    assert any("abbild-smoke.sh" in run for run in steps)
    assert {m["arch"] for m in docker["bauen"]["strategy"]["matrix"]["include"]} == {
        "amd64", "arm64"}
    # No tag before both architectures are built and smoked.
    assert docker["publish"]["needs"] == "bauen"


def test_parallel_full_run_still_checks_endpoint_coverage_over_all_workers() -> None:
    steps = yaml.safe_load((ROOT / ".github/workflows/ci.yml").read_text())["jobs"]["pruefen"]
    full = [s for s in steps["steps"] if s.get("if") == "needs.level.outputs.level == 'full'"]
    node = "tests/test_endpoint_coverage.py::test_every_endpoint_is_called_in_some_test"
    assert f"--deselect {node}" in full[0]["run"] and "-n auto" in full[0]["run"]
    assert node in full[1]["run"] and "-n " not in full[1]["run"]
    # What the parallel step leaves out runs in the second one, and the threshold covers both.
    for left_out in ("tests/test_gateway_health.py", "tests/test_login_pool.py"):
        assert f"--ignore={left_out}" in full[0]["run"] and left_out in full[1]["run"]
    assert "--cov-append --cov-fail-under=100" in full[1]["run"]
    assert full[0]["env"] == full[1]["env"] and "THERMOCTL_ENDPOINT_RECORD" in full[0]["env"]


def test_every_worker_gets_its_own_database() -> None:
    # The level job installs pytest and pyyaml only; conftest needs the app. The full run has it.
    pytest.importorskip("fastapi")
    from tests.conftest import _database_for_worker

    assert _database_for_worker("sqlite:///./test.db", "gw1") == "sqlite:///test-gw1.db"
    assert _database_for_worker("sqlite:///:memory:", "gw1") == "sqlite:///:memory:"
    got = _database_for_worker("mysql+pymysql://root:pruefen@127.0.0.1:3306/test", "gw2")
    assert got == "mysql+pymysql://root:pruefen@127.0.0.1:3306/test_gw2"
