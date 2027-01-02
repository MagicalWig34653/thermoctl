#!/usr/bin/env python3
"""Selects the test level of a change and judges the result (.github/workflows/ci.yml).

docs: only texts (links, credentials, the tests that read the docs).
small: a harmless area on the allowlist below: one database, one architecture, the area's tests.
full: everything. Anything that is not on the allowlist is full (heating control, login, rights,
secrets, migrations, deleting, mail, deploy, updates, CI and test tools, dependencies, shared code,
unknown files).

    test_level.py select    write the outputs for the current GitHub event to GITHUB_OUTPUT
    test_level.py docs      check links and credentials in all tracked Markdown files
    test_level.py gate      exit 1 unless the level's jobs are green (env NEEDS = toJSON(needs))
    test_level.py nightly   start a full run unless the current main commit already has one
"""

import json
import os
import re
import subprocess
import sys
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import unquote

ROOT = Path(__file__).resolve().parent.parent
WORKFLOW = "ci.yml"
JOBS = (
    "level", "docs", "frontend", "pruefen", "docker-build", "vorgaenger", "contracts",
    "matter-bridge", "rust", "image",
)
# Only main stores caches that every branch can read, so a change to these always runs there.
CACHED = {
    "pyproject.toml", "frontend/package-lock.json", "matter-bridge/package-lock.json",
    "rust/Cargo.lock", "rust/rust-toolchain.toml",
}
# Always part of a small run: every old path ends in the SPA, no dead paths, layering.
BASE = ("tests/test_architecture.py", "tests/test_no_dead_paths.py", "tests/test_smoke_test.py")
# Tests that read the documentation; they run for a docs change too.
DOC_TESTS = (
    "tests/test_docs_current.py",
    "tests/test_no_dead_paths.py",
    "tests/test_esp32_concept_images.py",
)

# (changed file, tests to run). Allowlist: what is not listed here is full.
PYTHON_AREAS = (
    (r"thermoctl/(domain/glossary\.py|data/glossar\.json)",
     ("test_glossary", "test_glossary_views", "test_landingpage", "test_ui_api_zones",
      "test_user_visible_effect_texts")),
    (r"thermoctl/domain/(history_report|zone_history_series)\.py",
     ("test_ui_api_reports", "test_zone_history_series")),
    (r"thermoctl/domain/(plant_diagram|data_flow|data_flow_mermaid)\.py",
     ("test_data_flow", "test_mapping_map_valve", "test_plant_diagram", "test_ui_api_devices")),
    (r"site/(?!.*package(-lock)?\.json).*|tools/landingpage/.*|tools/generate_landingpage\.py",
     ("test_landingpage",)),
)
# Appearance, help texts, read-only history and empty states. Every other screen can change
# heating, accounts or data and is therefore full.
FRONTEND_SMALL = re.compile(
    r"frontend/(src/(app\.css|styles/[\w-]+\.css|lib/(history|help|components/history|"
    r"components/states)/[\w./-]+\.(ts|svelte)|lib/views/HelpView\.svelte)"
    r"|tests/(history-[\w-]+|help-explanations|states|appearance-glow|accent-presets)\.test\.ts)"
)
FRONTEND_TESTS = (
    "test_assets", "test_spa_views", "test_static_delivery", "test_user_visible_effect_texts",
)
# Browser tests CI runs for a full run and for every small frontend change.
BROWSER = (
    "browser_tests/test_week_plan_short_labels.py",
    "browser_tests/test_hig_high.py",
    "browser_tests/test_hig_proposals.py",
    "browser_tests/test_locked_account_and_log.py",
    # Plus/Minus on the room page changes heating (D97A8012).
    "browser_tests/test_room_mode_setpoints.py",
    # The suggested sensor offset on the operations page (30AFA9B2).
    "browser_tests/test_emergency_offset_text.py",
)
BROWSER_TEST = re.compile(r"browser_tests/test_\w+\.py")


def is_docs(path: str) -> bool:
    # Texts the application shows live under thermoctl/ and frontend/; rust/LICENCES.md is
    # generated from the dependencies.
    if path.startswith((".github/", "thermoctl/", "tests/", "frontend/src/", "site/")):
        return False
    if path == "rust/LICENCES.md":
        return False
    return path.endswith(".md") or bool(
        re.fullmatch(r"docs/.+\.(png|jpe?g|svg|pdf|typ|txt|csv)", path)
    )


def _small(path: str) -> tuple[set[str], set[str]] | None:
    """(pytest files, browser test files) of a harmless file, or None = full."""
    if is_docs(path):
        return set(DOC_TESTS), set()
    if FRONTEND_SMALL.fullmatch(path):
        return {f"tests/{name}.py" for name in FRONTEND_TESTS}, set(BROWSER)
    if BROWSER_TEST.fullmatch(path):
        return set(), {path}
    for pattern, names in PYTHON_AREAS:
        files = {f"tests/{name}.py" for name in names}
        # A change to one of the area's own tests is as small as a change to the area.
        if re.fullmatch(pattern, path) or path in files:
            return files, set()
    return None


def select(paths: list[str], force: bool = False) -> dict[str, object]:
    found = [_small(path) for path in paths]
    if force or not paths or None in found:
        return {
            "level": "full",
            "databases": ["sqlite", "mariadb"],
            "platforms": ["linux/amd64", "linux/arm64"],
            "tests": "",
            "browser": " ".join(BROWSER),
        }
    if all(is_docs(path) for path in paths):
        return {"level": "docs", "databases": [], "platforms": [], "tests": "", "browser": ""}
    tests = set(BASE).union(*(files for files, _ in found if files is not None))
    browser = set().union(*(files for _, files in found))
    return {
        "level": "small",
        "databases": ["sqlite"],
        "platforms": ["linux/amd64"],
        # A deleted test file cannot be run.
        "tests": " ".join(sorted(t for t in tests if (ROOT / t).is_file())),
        "browser": " ".join(sorted(b for b in browser if (ROOT / b).is_file())),
    }


def expected(level: str, event: str, ref: str, reused: bool = False) -> list[str]:
    """Jobs that have to succeed."""
    if level == "docs":
        return ["level", "docs"]
    jobs = ["level", "docs"] if reused else ["level", "docs", "frontend", "pruefen"]
    # On a push docker.yml (`image`) builds and smokes both architectures before publishing.
    if event != "push":
        jobs.append("docker-build")
    if level == "full":
        # `vorgaenger` also depends on the newest release, not only on the files of this commit.
        jobs += ["vorgaenger"] if reused else ["vorgaenger", "contracts", "matter-bridge", "rust"]
    if event == "push" and (ref == "refs/heads/main" or ref.startswith("refs/tags/v")):
        jobs.append("image")
    return jobs


def gate(needs: dict, event: str = "pull_request", ref: str = "") -> list[str]:
    """Problems as text; empty = green. Skipped on purpose is fine, failed or cancelled never."""
    level = needs.get("level", {})
    got = level.get("outputs", {}).get("level")
    if level.get("result") != "success" or got not in ("docs", "small", "full"):
        return ["level selection did not succeed"]
    required = expected(got, event, ref, reused=bool(level["outputs"].get("reused")))
    return [
        f"{job}: {needs.get(job, {}).get('result', 'missing')}"
        for job in JOBS
        if (result := needs.get(job, {}).get("result")) != "success"
        and (job in required or result != "skipped")
    ]


def _git(*args: str) -> list[str]:
    out = subprocess.run(  # noqa: S603
        ["git", *args], capture_output=True, check=True, cwd=ROOT  # noqa: S607
    )
    return [p for p in out.stdout.decode().split("\0") if p]


def changed_paths(event_name: str, event: dict, ref: str) -> list[str]:
    """Changed files of the event, or [] (= full) where there is nothing reliable to compare."""
    diff = ("diff", "--name-only", "--no-renames", "-z")
    if event_name == "pull_request":
        return _git(*diff, "HEAD^1", "HEAD")  # merge commit of the pull request against its base
    if event_name == "push" and ref.startswith("refs/heads/"):
        try:
            return _git(*diff, event["before"], event["after"])
        except (subprocess.CalledProcessError, KeyError):
            return []  # new branch or rewritten history
    return []  # tags, manual and nightly runs


def green_run(
    get: Callable[[str], Any], level: str, before: str, tree: str, repo: str, now: datetime
) -> str:
    """The pull request run that already tested exactly the files `tree` of this push, or "".

    Only a run of this repository from the last day whose branch contained `before`: then the merge
    it tested is the branch itself.
    """
    runs = get(f"actions/workflows/{WORKFLOW}/runs?event=pull_request&status=success&per_page=50")
    for run in runs["workflow_runs"]:
        if run["head_commit"]["tree_id"] != tree:
            continue
        if (run["head_repository"] or {}).get("full_name") != repo:
            continue
        if now - datetime.fromisoformat(run["updated_at"]) > timedelta(hours=24):
            continue
        change = get(f"compare/{before}...{run['head_sha']}")
        files = {file["filename"] for file in change["files"]}
        # GitHub lists at most 300 files.
        if change["status"] != "ahead" or len(files) >= 300 or files & CACHED:
            continue
        jobs = get(f"actions/runs/{run['id']}/jobs?per_page=100")["jobs"]
        green = {job["name"] for job in jobs if job["conclusion"] == "success"}
        if green & {"test-scope (full)", f"test-scope ({level})"}:
            return str(run["html_url"])
    return ""


def reused(level: str, event: dict) -> str:
    """`green_run` for the push to main that runs now; anything unclear means testing again."""
    repo = os.environ["GITHUB_REPOSITORY"]
    try:
        return green_run(
            lambda path: json.loads(_gh("api", f"repos/{repo}/{path}")),
            level, event["before"], _git("rev-parse", "HEAD^{tree}")[0].strip(), repo,
            datetime.now(UTC),
        )
    except (subprocess.CalledProcessError, KeyError, TypeError, ValueError) as error:
        print(f"the earlier runs could not be read, so everything runs: {error!r}")
        return ""


LINK = re.compile(r"\]\(<?([^)>\s]+)>?(?:\s+\"[^\"]*\")?\)")
CREDENTIAL = re.compile(
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----\s*\n[A-Za-z0-9+/=]{40}"
    r"|\b(ghp|gho|ghs)_[A-Za-z0-9]{36}|\bgithub_pat_\w{60}|\bsk-ant-[\w-]{40}|\bAKIA[0-9A-Z]{16}\b"
)


def check_docs(files: list[Path]) -> list[str]:
    problems = []
    for file in files:
        text = file.read_text(encoding="utf-8")
        if CREDENTIAL.search(text):
            problems.append(f"{file}: looks like a credential")
        prose = re.sub(r"(?s)```.*?```|`[^`\n]*`", "", text)
        for target in LINK.findall(prose):
            path = unquote(target.split("#")[0])
            if path and not re.match(r"[a-z]+:|/", path) and not (file.parent / path).exists():
                problems.append(f"{file}: broken link {target}")
    return problems


def _gh(*args: str) -> str:
    return subprocess.run(  # noqa: S603
        ["gh", *args], capture_output=True, text=True, check=True  # noqa: S607
    ).stdout


def nightly() -> None:
    repo, sha = os.environ["GITHUB_REPOSITORY"], os.environ["GITHUB_SHA"]
    runs = json.loads(
        _gh("api", f"repos/{repo}/actions/workflows/{WORKFLOW}/runs?head_sha={sha}&status=success")
    )
    for run in runs["workflow_runs"]:
        jobs = json.loads(_gh("api", f"repos/{repo}/actions/runs/{run['id']}/jobs?per_page=100"))
        if any(
            job["name"] == "test-scope (full)" and job["conclusion"] == "success"
            for job in jobs["jobs"]
        ):
            print(f"{sha} already has a green full run: {run['html_url']}")
            return
    _gh("workflow", "run", WORKFLOW, "--repo", repo, "--ref", "main")
    print(f"full run started for {sha}")


def main(argv: list[str]) -> int:
    command = argv[0] if argv else ""
    if command == "select":
        event = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_text())
        name = os.environ["GITHUB_EVENT_NAME"]
        labels = [label["name"] for label in event.get("pull_request", {}).get("labels", [])]
        got = select(
            changed_paths(name, event, os.environ["GITHUB_REF"]), force="full-tests" in labels
        )
        on_main = name == "push" and os.environ["GITHUB_REF"] == "refs/heads/main"
        got["reused"] = reused(str(got["level"]), event) if on_main else ""
        lines = "".join(
            f"{key}={value if isinstance(value, str) else json.dumps(value)}\n"
            for key, value in got.items()
        )
        print(lines, end="")
        with open(os.environ["GITHUB_OUTPUT"], "a") as handle:
            handle.write(lines)
    elif command == "docs":
        problems = check_docs([ROOT / p for p in _git("ls-files", "-z", "*.md")])
        print("\n".join(problems) or "links and credentials: nothing found")
        return 1 if problems else 0
    elif command == "gate":
        problems = gate(
            json.loads(os.environ["NEEDS"]),
            os.environ["GITHUB_EVENT_NAME"],
            os.environ["GITHUB_REF"],
        )
        print("\n".join(problems) or "all required jobs succeeded")
        return 1 if problems else 0
    elif command == "nightly":
        nightly()
    else:
        print(__doc__, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
