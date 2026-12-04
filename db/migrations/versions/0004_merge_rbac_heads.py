"""Merge the normalized RBAC and read-only RLS migration branches.

Revision ID: 0004_merge_rbac_heads
Revises: 0003_multitenant_rbac, 0003_read_only_owner_rls
Create Date: 2026-12-01
"""
from __future__ import annotations

revision = "0004_merge_rbac_heads"
down_revision = ("0003_multitenant_rbac", "0003_read_only_owner_rls")
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Record that both schema/security branches have been applied."""


def downgrade() -> None:
    """The merge marker has no schema changes and is safe to remove."""
