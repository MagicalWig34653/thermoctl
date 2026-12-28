"""Water meter rights, settings and flow acknowledgement (card 0E1BC613). Additive only.

`meter.read` goes into no group. `meter.manage` goes to the groups that already manage
devices plant-wide, so that an upgraded installation can adopt a meter at all.

Revision ID: c5a8e2f7d914
Revises: b7e2c4a91f63
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "c5a8e2f7d914"
down_revision: str | Sequence[str] | None = "b7e2c4a91f63"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SETTINGS = (
    ("meter_flow_alert_enabled", sa.Boolean(), sa.true()),
    ("meter_flow_alert_hours", sa.Integer(), sa.text("6")),
    ("meter_cutoff_month", sa.Integer(), sa.text("12")),
    ("meter_cutoff_day", sa.Integer(), sa.text("31")),
    ("meter_reading_retention_days", sa.Integer(), sa.text("30")),
    ("meter_day_retention_days", sa.Integer(), sa.text("1095")),
)


def _execute(sql: str, **values: str) -> None:
    # Statements only, no query: this also has to work as offline SQL.
    op.execute(sa.text(sql).bindparams(**values))


def _add_permission(code: str, description: str, zone_scoped: str) -> None:
    _execute(
        "INSERT INTO permission (code, description, is_zone_scoped) "  # noqa: S608
        f"SELECT :code, :description, {zone_scoped} FROM (SELECT 1 AS one) AS once "
        "WHERE NOT EXISTS (SELECT 1 FROM permission WHERE code = :code)",
        code=code,
        description=description,
    )


def upgrade() -> None:
    for name, kind, default in SETTINGS:
        op.add_column("setting", sa.Column(name, kind, server_default=default, nullable=False))
    op.add_column("meter_point", sa.Column("flow_confirmed_at", sa.DateTime(), nullable=True))
    op.add_column("meter_point", sa.Column("flow_snoozed_until", sa.DateTime(), nullable=True))
    _add_permission("meter.read", "Wasserverbrauch und Zählerstände sehen", "TRUE")
    _add_permission(
        "meter.manage", "Zähler übernehmen, tauschen, entfernen und einstellen", "FALSE"
    )
    _execute(
        "INSERT INTO group_permission (access_group_id, permission_id, zone_id) "
        "SELECT gp.access_group_id, new.id, NULL "
        "FROM group_permission gp "
        "JOIN permission p ON p.id = gp.permission_id "
        "JOIN permission new ON new.code = :code "
        "WHERE p.code = 'device.manage' AND gp.zone_id IS NULL "
        "AND NOT EXISTS ("
        "  SELECT 1 FROM group_permission present "
        "  WHERE present.access_group_id = gp.access_group_id "
        "    AND present.permission_id = new.id AND present.zone_id IS NULL"
        ")",
        code="meter.manage",
    )


def downgrade() -> None:
    for code in ("meter.read", "meter.manage"):
        for table in ("group_permission", "api_token_permission", "oauth_code_permission"):
            _execute(
                f"DELETE FROM {table} WHERE permission_id IN "  # noqa: S608
                "(SELECT id FROM permission WHERE code = :code)",
                code=code,
            )
        _execute("DELETE FROM permission WHERE code = :code", code=code)
    op.drop_column("meter_point", "flow_snoozed_until")
    op.drop_column("meter_point", "flow_confirmed_at")
    for name, _kind, _default in reversed(SETTINGS):
        op.drop_column("setting", name)
