"""`as_utc` and `utc_iso`: a naive database moment gets its zone (card 657157CF)."""

from datetime import UTC, datetime

from thermoctl.domain.time import as_utc, utc_iso


def test_a_naive_moment_is_read_as_utc() -> None:
    moment = datetime(2026, 12, 19, 12, 30)

    assert as_utc(moment) == datetime(2026, 12, 19, 12, 30, tzinfo=UTC)
    assert as_utc(moment).tzinfo is UTC
    assert utc_iso(moment) == "2026-12-19T12:30:00+00:00"


def test_none_stays_none() -> None:
    assert as_utc(None) is None
    assert utc_iso(None) is None
