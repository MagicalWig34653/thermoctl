"""Regenerates the Python contract fixtures: `python tools/contracts/generate.py --write`."""

import importlib
import logging
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
OUTPUT = ROOT / "contracts"
# Only these directories belong to this generator (matter/ and fleet/ have their own).
DIRECTORIES = ("api", "control", "documents", "metering", "mqtt", "scenarios")
MODULES = (
    "control",
    "decimals",
    "random_cases",
    "directed_cases",
    "scenarios",
    "metering",
    "mqtt",
    "documents",
    "rest",
)


def build() -> dict[str, str]:
    """All fixtures as `relative path -> file content`, generated in memory."""
    for path in (str(HERE), str(ROOT)):
        if path not in sys.path:
            sys.path.insert(0, path)
    previous = logging.root.manager.disable
    logging.disable(logging.CRITICAL)
    try:
        files: dict[str, str] = {}
        for name in MODULES:
            files.update(importlib.import_module(name).build())
        return files
    finally:
        logging.disable(previous)


def committed() -> dict[str, str]:
    return {
        p.relative_to(OUTPUT).as_posix(): p.read_text(encoding="utf-8")
        for directory in DIRECTORIES
        for p in (OUTPUT / directory).rglob("*.json")
    }


def main() -> int:
    if sys.argv[1:] != ["--write"]:
        print("usage: generate.py --write", file=sys.stderr)
        return 2
    files = build()
    for stale in committed().keys() - files.keys():
        (OUTPUT / stale).unlink()
    for name, content in files.items():
        (OUTPUT / name).parent.mkdir(parents=True, exist_ok=True)
        (OUTPUT / name).write_text(content, encoding="utf-8")
        print(name)
    return 0


if __name__ == "__main__":
    sys.exit(main())
