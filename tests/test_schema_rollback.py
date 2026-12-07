"""Start the older application against a database upgraded by newer code."""

import shutil
from pathlib import Path

import pytest
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import Engine, create_engine, inspect, select, text
from starlette.testclient import TestClient

from tests.test_migrations import _alembic
from thermoctl.app import create_app
from thermoctl.config import get_settings
from thermoctl.db import schema_state
from thermoctl.db.schema_state import (
    ROLLBACK_BASE_REVISION,
    SchemaMismatch,
    check_schema,
    database_heads,
    may_record_rollback,
    rollback_compatibility,
)
from tools import vorgaenger_pruefung

FUTURE = "fffabc123456"
# A state on main between two releases, after the rollback base.
MIDDLE = "fffabc000001"


def additive_migration(path: Path, head: str) -> Path:
    path.write_text(
        "import sqlalchemy as sa\n"
        "from alembic import op\n"
        f"revision = {FUTURE!r}\n"
        f"down_revision = {head!r}\n"
        "def upgrade():\n"
        "    op.add_column('zone', sa.Column('future_note', sa.String(50)))\n"
        "def downgrade():\n"
        "    op.drop_column('zone', 'future_note')\n"
    )
    return path


def _future_config(tmp_path: Path, *, middle: bool = False) -> Path:
    config = Path("alembic.ini")
    (head,) = ScriptDirectory.from_config(Config(str(config))).get_heads()
    scripts = tmp_path / "migrations"
    shutil.copytree("migrations", scripts)
    if middle:
        (scripts / "versions" / f"{MIDDLE}_middle.py").write_text(
            f"revision = {MIDDLE!r}\n"
            f"down_revision = {head!r}\n"
            "def upgrade():\n"
            "    pass\n"
            "def downgrade():\n"
            "    pass\n"
        )
        head = MIDDLE
    additive_migration(scripts / "versions" / f"{FUTURE}_add_column.py", head)
    future_config = tmp_path / config.name
    future_config.write_text(
        config.read_text().replace("script_location = migrations", f"script_location = {scripts}")
    )
    return future_config


@pytest.mark.migration
def test_older_app_starts_without_restamping_a_compatible_upgrade(
    migrations_database_url: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    url = migrations_database_url
    future_config = _future_config(tmp_path)
    engine = create_engine(url)
    try:
        reset = _alembic(url, "downgrade", "base")
        assert reset.returncode == 0, reset.stderr
        initial = _alembic(url, "upgrade", "head")
        assert initial.returncode == 0, initial.stderr
        upgrade = _alembic(url, "-c", str(future_config), "upgrade", "head")
        assert upgrade.returncode == 0, upgrade.stderr
        assert database_heads(engine) == (FUTURE,)

        start = _alembic(url, "-x", "container_start=1", "upgrade", "head")
        assert start.returncode == 0, start.stderr
        manual = _alembic(url, "upgrade", "head")
        assert manual.returncode != 0
        assert f"Can't locate revision identified by '{FUTURE}'" in manual.stderr

        with monkeypatch.context() as environment:
            environment.setenv("THERMOCTL_DATABASE_URL", url)
            get_settings.cache_clear()
            with TestClient(create_app()) as client:
                assert client.get("/healthz").status_code == 200

        assert database_heads(engine) == (FUTURE,)
        with engine.connect() as connection:
            connection.execute(text("SELECT future_note FROM zone"))

        # A valid rollback record covers exactly one database head.
        with engine.begin() as connection:
            connection.execute(text("INSERT INTO alembic_version VALUES ('another_head')"))
        try:
            with pytest.raises(SchemaMismatch, match="another_head"):
                check_schema(engine)
        finally:
            with engine.begin() as connection:
                connection.execute(
                    text("DELETE FROM alembic_version WHERE version_num = 'another_head'")
                )

        # A manual stamp to the same revision discards the proof. Matching
        # columns and a revision identifier alone cannot authorize rollback.
        stamp = _alembic(url, "-c", str(future_config), "stamp", "--purge", "head")
        assert stamp.returncode == 0, stamp.stderr
        blocked = _alembic(url, "-x", "container_start=1", "upgrade", "head")
        assert blocked.returncode != 0
        assert f"Can't locate revision identified by '{FUTURE}'" in blocked.stderr
        with monkeypatch.context() as environment:
            environment.setenv("THERMOCTL_DATABASE_URL", url)
            get_settings.cache_clear()
            with pytest.raises(SchemaMismatch, match=FUTURE), TestClient(create_app()):
                pytest.fail("An unproven revision must not start")
    finally:
        get_settings.cache_clear()
        restore = _alembic(url, "-c", str(future_config), "downgrade", "base")
        engine.dispose()
        assert restore.returncode == 0, restore.stderr


def _zone_columns(engine: Engine) -> set[str]:
    return {column["name"] for column in inspect(engine).get_columns("zone")}


@pytest.mark.migration
def test_failed_upgrade_revokes_the_previous_rollback_record(
    migrations_database_url: str, tmp_path: Path,
) -> None:
    url = migrations_database_url
    future_config = _future_config(tmp_path)
    engine = create_engine(url)
    broken = tmp_path / "migrations" / "versions" / "failed_upgrade.py"
    try:
        for args in (("downgrade", "base"), ("upgrade", "head")):
            result = _alembic(url, *args)
            assert result.returncode == 0, result.stderr
        upgrade = _alembic(url, "-c", str(future_config), "upgrade", "head")
        assert upgrade.returncode == 0, upgrade.stderr
        check_schema(engine)

        broken.write_text(
            "import sqlalchemy as sa\n"
            "from alembic import op\n"
            "revision = 'badabc123456'\n"
            f"down_revision = {FUTURE!r}\n"
            "def upgrade():\n"
            "    op.add_column('zone', sa.Column('interrupted', sa.String(50)))\n"
            "    raise RuntimeError('interrupted after DDL')\n"
        )
        failed = _alembic(url, "-c", str(future_config), "upgrade", "head")
        assert failed.returncode != 0
        assert "interrupted after DDL" in failed.stderr
        assert database_heads(engine) == (FUTURE,)
        # MariaDB behält das DDL des abgebrochenen Schritts, SQLite rollt den ganzen
        # Lauf zurück. Widerrufen sein muss die Freigabe in beiden Fällen.
        ddl_behalten = engine.dialect.name != "sqlite"
        assert ("interrupted" in _zone_columns(engine)) == ddl_behalten
        try:
            start = _alembic(url, "-x", "container_start=1", "upgrade", "head")
            assert start.returncode != 0
            assert f"Can't locate revision identified by '{FUTURE}'" in start.stderr
            with pytest.raises(SchemaMismatch, match=FUTURE):
                check_schema(engine)
        finally:
            if ddl_behalten:
                with engine.begin() as connection:
                    connection.execute(text("ALTER TABLE zone DROP COLUMN interrupted"))
    finally:
        broken.unlink(missing_ok=True)
        restore = _alembic(url, "-c", str(future_config), "downgrade", "base")
        engine.dispose()
        assert restore.returncode == 0, restore.stderr


@pytest.mark.migration
def test_restarting_the_newer_version_keeps_the_rollback_record(
    migrations_database_url: str, tmp_path: Path,
) -> None:
    """The revocation before a run must not hit runs that change nothing.

    Otherwise every restart of the newer container would discard the record,
    and the rollback it was written for would fail in exactly the normal case.
    """
    url = migrations_database_url
    future_config = _future_config(tmp_path)
    try:
        for args in (("downgrade", "base"), ("upgrade", "head")):
            result = _alembic(url, *args)
            assert result.returncode == 0, result.stderr
        upgrade = _alembic(url, "-c", str(future_config), "upgrade", "head")
        assert upgrade.returncode == 0, upgrade.stderr

        for args in (("-x", "container_start=1", "upgrade", "head"), ("upgrade", "head")):
            restart = _alembic(url, "-c", str(future_config), *args)
            assert restart.returncode == 0, restart.stderr

        start = _alembic(url, "-x", "container_start=1", "upgrade", "head")
        assert start.returncode == 0, start.stderr
        assert "Rückfall verweigert" not in start.stderr
    finally:
        restore = _alembic(url, "-c", str(future_config), "downgrade", "base")
        assert restore.returncode == 0, restore.stderr


@pytest.mark.migration
def test_a_refused_rollback_says_why_and_what_to_do(
    migrations_database_url: str, tmp_path: Path,
) -> None:
    url = migrations_database_url
    future_config = _future_config(tmp_path)
    engine = create_engine(url)
    try:
        for args in (("downgrade", "base"), ("upgrade", "head")):
            result = _alembic(url, *args)
            assert result.returncode == 0, result.stderr
        for args in (("upgrade", "head"), ("stamp", "--purge", "head")):
            result = _alembic(url, "-c", str(future_config), *args)
            assert result.returncode == 0, result.stderr

        start = _alembic(url, "-x", "container_start=1", "upgrade", "head")
        assert start.returncode != 0
        assert f"Rückfall verweigert: Die Datenbank steht auf {FUTURE}" in start.stderr
        assert "Datensicherung von vor dem Upgrade" in start.stderr
        assert f"Can't locate revision identified by '{FUTURE}'" in start.stderr
        with pytest.raises(SchemaMismatch) as refused:
            check_schema(engine)
        assert "Rückfallfreigabe" in str(refused.value)
        assert "Datensicherung von vor dem Upgrade" in str(refused.value)
    finally:
        engine.dispose()
        restore = _alembic(url, "-c", str(future_config), "downgrade", "base")
        assert restore.returncode == 0, restore.stderr


@pytest.mark.migration
def test_container_start_with_several_heads_stops_before_any_change(
    migrations_database_url: str, tmp_path: Path,
) -> None:
    url = migrations_database_url
    future_config = _future_config(tmp_path)
    (head,) = ScriptDirectory.from_config(Config("alembic.ini")).get_heads()
    (tmp_path / "migrations" / "versions" / "second_head.py").write_text(
        "revision = 'eeeabc123456'\n"
        f"down_revision = {head!r}\n"
        "def upgrade():\n"
        "    pass\n"
    )
    engine = create_engine(url)
    try:
        for args in (("downgrade", "base"), ("upgrade", "head")):
            result = _alembic(url, *args)
            assert result.returncode == 0, result.stderr

        start = _alembic(
            url, "-c", str(future_config), "-x", "container_start=1", "upgrade", "head"
        )
        assert start.returncode != 0
        assert "Multiple head revisions" in start.stderr
        assert database_heads(engine) == (head,)
    finally:
        engine.dispose()
        restore = _alembic(url, "downgrade", "base")
        assert restore.returncode == 0, restore.stderr


@pytest.mark.migration
def test_offline_sql_revokes_the_rollback_record_before_its_first_change(
    migrations_database_url: str, tmp_path: Path,
) -> None:
    url = migrations_database_url
    future_config = _future_config(tmp_path)
    scripts = ScriptDirectory.from_config(Config("alembic.ini"))
    (head,) = scripts.get_heads()

    forward = _alembic(url, "-c", str(future_config), "upgrade", f"{head}:{FUTURE}", "--sql")
    assert forward.returncode == 0, forward.stderr
    revoke = forward.stdout.index("DELETE FROM schema_rollback_compatibility")
    assert revoke < forward.stdout.index("future_note")

    # Before the table exists, there is nothing to revoke -- and nothing may refer to it.
    table_revision = "ee47c3bf319d"  # the step that creates it, not necessarily the head
    before = scripts.get_revision(table_revision).down_revision
    creating = _alembic(url, "upgrade", f"{before}:{table_revision}", "--sql")
    assert creating.returncode == 0, creating.stderr
    assert "DELETE FROM schema_rollback_compatibility" not in creating.stdout


def _older_config(tmp_path: Path, newer_config: Path, head: str) -> Path:
    """The migration directory of an older image whose Alembic head is ``head``."""
    newer = ScriptDirectory.from_config(Config(str(newer_config)))
    scripts = tmp_path / f"older_{head}"
    shutil.copytree(newer.dir, scripts, ignore=shutil.ignore_patterns("__pycache__"))
    known = {revision.revision for revision in newer.iterate_revisions(head, "base")}
    for revision in newer.walk_revisions():
        if revision.revision not in known:
            assert revision.path is not None
            (scripts / Path(revision.path).relative_to(newer.dir)).unlink()
    config = tmp_path / f"older_{head}.ini"
    config.write_text(
        Path("alembic.ini").read_text().replace(
            "script_location = migrations", f"script_location = {scripts}"
        )
    )
    assert ScriptDirectory.from_config(Config(str(config))).get_heads() == [head]
    return config


def _rollback_records(engine: Engine) -> set[tuple[str, str]]:
    with engine.connect() as connection:
        return {
            (revision, previous)
            for revision, previous in connection.execute(
                select(
                    rollback_compatibility.c.revision,
                    rollback_compatibility.c.previous_revision,
                )
            )
        }


def _start_older_image(
    url: str, engine: Engine, older_config: Path, older_head: str,
    monkeypatch: pytest.MonkeyPatch, *, allowed: bool,
) -> None:
    """Container start and startup check of the image whose head is ``older_head``."""
    start = _alembic(url, "-c", str(older_config), "-x", "container_start=1", "upgrade", "head")
    monkeypatch.setattr(schema_state, "migration_head", lambda: older_head)
    if allowed:
        assert start.returncode == 0, start.stderr
        assert "Rückfall verweigert" not in start.stderr
        check_schema(engine)
    else:
        assert start.returncode != 0
        assert f"Rückfall verweigert: Die Datenbank steht auf {FUTURE}" in start.stderr
        with pytest.raises(SchemaMismatch, match="Rückfallfreigabe"):
            check_schema(engine)
    assert database_heads(engine) == (FUTURE,)


@pytest.mark.migration
def test_upgrade_from_the_rollback_base_records_the_rollback(
    migrations_database_url: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The base is the head of the last release: rollback to it is the N−1 case."""
    url = migrations_database_url
    future_config = _future_config(tmp_path)
    engine = create_engine(url)
    try:
        for args in (("downgrade", "base"), ("upgrade", ROLLBACK_BASE_REVISION)):
            result = _alembic(url, *args)
            assert result.returncode == 0, result.stderr
        upgrade = _alembic(url, "-c", str(future_config), "upgrade", "head")
        assert upgrade.returncode == 0, upgrade.stderr

        assert _rollback_records(engine) == {(FUTURE, ROLLBACK_BASE_REVISION)}
        older = _older_config(tmp_path, future_config, ROLLBACK_BASE_REVISION)
        _start_older_image(url, engine, older, ROLLBACK_BASE_REVISION, monkeypatch, allowed=True)
    finally:
        engine.dispose()
        restore = _alembic(url, "-c", str(future_config), "downgrade", "base")
        assert restore.returncode == 0, restore.stderr


@pytest.mark.migration
def test_upgrade_skipping_a_release_records_no_rollback(
    migrations_database_url: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Expand/Contract allows the release after next to narrow without a marker.

    An upgrade starting before the base crosses such a release boundary, so the
    image it started from may lack a column it reads. No record, no rollback.
    """
    url = migrations_database_url
    future_config = _future_config(tmp_path)
    before_base = ScriptDirectory.from_config(Config("alembic.ini")).get_revision(
        ROLLBACK_BASE_REVISION
    ).down_revision
    assert isinstance(before_base, str)
    engine = create_engine(url)
    try:
        for args in (("downgrade", "base"), ("upgrade", before_base)):
            result = _alembic(url, *args)
            assert result.returncode == 0, result.stderr
        upgrade = _alembic(url, "-c", str(future_config), "upgrade", "head")
        assert upgrade.returncode == 0, upgrade.stderr

        assert _rollback_records(engine) == set()
        older = _older_config(tmp_path, future_config, before_base)
        _start_older_image(url, engine, older, before_base, monkeypatch, allowed=False)
    finally:
        engine.dispose()
        restore = _alembic(url, "-c", str(future_config), "downgrade", "base")
        assert restore.returncode == 0, restore.stderr


@pytest.mark.migration
def test_upgrade_from_a_state_after_the_base_records_the_rollback(
    migrations_database_url: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """States on main between two releases lie in one Expand window."""
    url = migrations_database_url
    future_config = _future_config(tmp_path, middle=True)
    engine = create_engine(url)
    try:
        reset = _alembic(url, "downgrade", "base")
        assert reset.returncode == 0, reset.stderr
        for target in (MIDDLE, "head"):
            result = _alembic(url, "-c", str(future_config), "upgrade", target)
            assert result.returncode == 0, result.stderr

        assert _rollback_records(engine) == {(FUTURE, MIDDLE)}
        older = _older_config(tmp_path, future_config, MIDDLE)
        _start_older_image(url, engine, older, MIDDLE, monkeypatch, allowed=True)
    finally:
        engine.dispose()
        restore = _alembic(url, "-c", str(future_config), "downgrade", "base")
        assert restore.returncode == 0, restore.stderr


def test_only_the_base_and_its_descendants_may_record_a_rollback() -> None:
    scripts = ScriptDirectory.from_config(Config("alembic.ini"))
    (head,) = scripts.get_heads()
    before_base = scripts.get_revision(ROLLBACK_BASE_REVISION).down_revision
    assert isinstance(before_base, str)

    assert may_record_rollback(scripts, ROLLBACK_BASE_REVISION)
    assert may_record_rollback(scripts, head)
    assert not may_record_rollback(scripts, before_base)
    # Unknown revision, or a base this history does not contain: in doubt, no record.
    assert not may_record_rollback(scripts, "000000000000")
    assert not may_record_rollback(scripts, head, base="000000000000")


def test_rollback_base_is_a_revision_of_this_history() -> None:
    scripts = ScriptDirectory.from_config(Config("alembic.ini"))
    assert scripts.get_revision(ROLLBACK_BASE_REVISION) is not None


def test_n1_check_stops_when_the_rollback_base_is_stale(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
) -> None:
    """The CI job compares the base with the head of the previous release image."""
    abbild = "ghcr.io/beispiel/thermoctl:9.9.9"
    monkeypatch.setattr(
        vorgaenger_pruefung, "_kopf_des_vorgaengers", lambda _abbild: "abc123def456"
    )
    monkeypatch.setattr(vorgaenger_pruefung, "_unterstuetzt_rueckfall", lambda _abbild: True)

    def no_migration(*_args: object) -> str:
        pytest.fail("Mit veralteter Basis darf die Prüfung nicht migrieren")

    monkeypatch.setattr(vorgaenger_pruefung, "_migrieren_und_befuellen", no_migration)

    assert vorgaenger_pruefung.pruefen(abbild, "sqlite", []) == 1
    ausgabe = capsys.readouterr().out
    assert (
        f"Nach der Freigabe {abbild} ROLLBACK_BASE_REVISION in thermoctl/db/schema_state.py "
        "auf abc123def456 setzen" in ausgabe
    )
    assert ROLLBACK_BASE_REVISION in ausgabe


def test_n1_check_accepts_the_matching_rollback_base() -> None:
    assert vorgaenger_pruefung.basisabgleich("x:1", ROLLBACK_BASE_REVISION) is None
