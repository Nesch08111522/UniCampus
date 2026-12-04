"""Persist the selected operating membership on each login session.

Revision ID: 0002_active_membership_context
Revises: 0001_initial
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0002_active_membership_context"
down_revision = "0001_initial"
branch_labels = None
depends_on = None


def _membership_table(inspector: sa.Inspector) -> str:
    tables = set(inspector.get_table_names(schema="public"))
    if "memberships" in tables and "user_memberships" in tables:
        raise RuntimeError(
            "Ambiguous schema: both memberships and user_memberships exist; reconcile before upgrade."
        )
    if "user_memberships" in tables:
        return "user_memberships"
    if "memberships" in tables:
        return "memberships"
    raise RuntimeError("No membership table exists for sessions.active_membership_id.")


def _has_membership_foreign_key(
    inspector: sa.Inspector, membership_table: str
) -> bool:
    return any(
        foreign_key.get("constrained_columns") == ["active_membership_id"]
        and foreign_key.get("referred_table") == membership_table
        and foreign_key.get("referred_columns") == ["id"]
        for foreign_key in inspector.get_foreign_keys("sessions")
    )


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    membership_table = _membership_table(inspector)
    session_columns = {column["name"] for column in inspector.get_columns("sessions")}

    if "active_membership_id" not in session_columns:
        op.add_column(
            "sessions",
            sa.Column("active_membership_id", sa.Uuid(), nullable=True),
        )
        op.create_foreign_key(
            f"fk_sessions_active_membership_id_{membership_table}",
            "sessions",
            membership_table,
            ["active_membership_id"],
            ["id"],
            ondelete="SET NULL",
        )
    elif not _has_membership_foreign_key(inspector, membership_table):
        op.create_foreign_key(
            f"fk_sessions_active_membership_id_{membership_table}",
            "sessions",
            membership_table,
            ["active_membership_id"],
            ["id"],
            ondelete="SET NULL",
        )


def downgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    if "sessions" not in inspector.get_table_names():
        return

    session_columns = {column["name"] for column in inspector.get_columns("sessions")}
    if "active_membership_id" not in session_columns:
        return

    foreign_key = next(
        (
            item
            for item in inspector.get_foreign_keys("sessions")
            if item.get("constrained_columns") == ["active_membership_id"]
            and item.get("referred_table") == "memberships"
        ),
        None,
    )
    if foreign_key and foreign_key.get("name"):
        op.drop_constraint(foreign_key["name"], "sessions", type_="foreignkey")
    op.drop_column("sessions", "active_membership_id")
