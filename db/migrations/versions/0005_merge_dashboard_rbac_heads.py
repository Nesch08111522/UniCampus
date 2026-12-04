"""Merge the dashboard permission and normalized RBAC/RLS branches.

Revision ID: 0005_merge_dashboard_rbac_heads
Revises: 0004_dashboard_role_permissions, 0004_merge_rbac_heads
Create Date: 2026-12-01
"""
from __future__ import annotations

revision = "0005_merge_dashboard_rbac_heads"
down_revision = ("0004_dashboard_role_permissions", "0004_merge_rbac_heads")
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Record that dashboard permissions and RBAC/RLS branches are applied."""


def downgrade() -> None:
    """The merge marker contains no schema or data changes."""
