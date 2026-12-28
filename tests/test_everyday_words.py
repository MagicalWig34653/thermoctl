"""The approved everyday words hold in every text people read from the server."""

import json
import re
from pathlib import Path

from thermoctl.db.models.lookup import COMMAND_OUTCOMES, PERMISSIONS
from thermoctl.domain.integration_functions import CATALOGS
from thermoctl.domain.number_text import duration_text

ROOT = Path(__file__).resolve().parents[1]
REPLACED = re.compile(r"(?i)\bunscharf|trockenlauf|festtakt|scharf schalt|scharfschalt")


def test_glossary_terms_and_explanations_use_the_new_words() -> None:
    entries = json.loads((ROOT / "thermoctl/data/glossar.json").read_text())["entries"]
    for entry in entries:
        shown = [entry["term"], entry["short"], entry["explanation"], *entry.get("synonyms", [])]
        assert not [text for text in shown if REPLACED.search(text)], entry["id"]


def test_stored_labels_use_the_new_words() -> None:
    shown = [label for _code, label, *_ in (*PERMISSIONS, *COMMAND_OUTCOMES)]
    assert not [label for label in shown if REPLACED.search(label)]


def test_apple_home_functions_use_the_new_words() -> None:
    assert not REPLACED.search(repr(CATALOGS))


def test_durations_read_like_the_settings() -> None:
    assert duration_text(1800) == "30 Minuten"
    assert duration_text(3600) == "1 Stunde"
    assert duration_text(90) == "90 Sekunden"
    assert duration_text(0) == "0 Sekunden"
