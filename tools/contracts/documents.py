"""Contract documents: OpenAPI, the MCP tool list and the migrated database schema."""

import asyncio
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

from common import render
from database import clean_environment
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import sessionmaker

from thermoctl.app import create_app
from thermoctl.mcp import server as mcp_server

ROOT = Path(__file__).resolve().parents[2]


def _openapi() -> dict[str, Any]:
    with clean_environment("sqlite://"):
        document = create_app().openapi()
    # The release number would make every release look like a contract change.
    return {**document, "info": {**document["info"], "version": "0.0.0"}}


def _mcp_tools() -> list[dict[str, Any]]:
    server = mcp_server._mcp_server_class()("thermoctl")
    mcp_server._register_tools(server, sessionmaker(), "unused")
    tools = asyncio.run(server.list_tools())
    return [tool.model_dump(mode="json", by_alias=True, exclude_none=True) for tool in tools]


def _schema() -> dict[str, Any]:
    """Migrates an empty SQLite file in a subprocess (Alembic reconfigures logging)."""
    with tempfile.TemporaryDirectory() as directory:
        url = f"sqlite:///{directory}/schema.db"
        environment = {k: v for k, v in os.environ.items() if not k.startswith("THERMOCTL_")}
        environment |= {"THERMOCTL_DATABASE_URL": url, "THERMOCTL_SECRET_KEY": "x" * 48}
        subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"], cwd=ROOT,
                       env=environment, check=True, capture_output=True)
        engine = create_engine(url)
        inspector = inspect(engine)
        with engine.connect() as connection:
            head = connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
        tables = {}
        for table in sorted(inspector.get_table_names()):
            def by_text(items: list[Any]) -> list[Any]:
                return sorted(items, key=str)

            tables[table] = {
                "columns": [{**c, "type": str(c["type"])} for c in inspector.get_columns(table)],
                "primary_key": inspector.get_pk_constraint(table),
                "foreign_keys": by_text(inspector.get_foreign_keys(table)),
                "unique": by_text(inspector.get_unique_constraints(table)),
                "checks": by_text(inspector.get_check_constraints(table)),
                "indexes": by_text(inspector.get_indexes(table)),
            }
        engine.dispose()
    return {"alembic_head": head, "tables": tables}


def build() -> dict[str, str]:
    return {
        "documents/openapi.json": render(_openapi()),
        "documents/mcp_tools.json": render(_mcp_tools()),
        "documents/db_schema.json": render(_schema()),
    }
