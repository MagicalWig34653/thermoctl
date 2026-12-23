"""Throwaway databases for the generators: SQLite, or MariaDB next to the test database."""

import os
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy import create_engine, make_url, text

from thermoctl.config import get_settings


@contextmanager
def empty_database() -> Iterator[str]:
    """Yields the URL of a database this module may freely drop tables in.

    Never the test database itself: the pytest `engine` fixture lives in it.
    """
    configured = os.environ.get("THERMOCTL_TEST_DATABASE_URL", "")
    if configured.startswith(("mysql", "mariadb")):
        url = make_url(configured)
        name = f"{url.database}_contracts"
        server = create_engine(url)
        with server.connect() as connection:
            connection.execute(text(f"DROP DATABASE IF EXISTS `{name}`"))
            connection.execute(text(f"CREATE DATABASE `{name}`"))
        try:
            yield url.set(database=name).render_as_string(hide_password=False)
        finally:
            with server.connect() as connection:
                connection.execute(text(f"DROP DATABASE IF EXISTS `{name}`"))
            server.dispose()
    else:
        with tempfile.TemporaryDirectory() as directory:
            yield f"sqlite:///{directory}/contracts.db"


@contextmanager
def clean_environment(database_url: str) -> Iterator[None]:
    """Only the two settings the app needs; whatever THERMOCTL_* the caller has is hidden."""
    saved = {k: v for k, v in os.environ.items() if k.startswith("THERMOCTL_")}
    for key in saved:
        del os.environ[key]
    os.environ["THERMOCTL_DATABASE_URL"] = database_url
    os.environ["THERMOCTL_SECRET_KEY"] = "x" * 48
    get_settings.cache_clear()
    try:
        yield
    finally:
        for key in ("THERMOCTL_DATABASE_URL", "THERMOCTL_SECRET_KEY"):
            del os.environ[key]
        os.environ.update(saved)
        get_settings.cache_clear()
