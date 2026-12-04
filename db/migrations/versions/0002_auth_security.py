"""Add durable identity audit and login-throttle storage.

Revision ID: 0002_auth_security
Revises: 0001_initial
Create Date: 2026-12-01
"""
from __future__ import annotations

from alembic import op

from unifood.persistence.models import AuthAuditEvent, LoginThrottle
from unifood.persistence.rls import apply_rls

revision = "0002_auth_security"
down_revision = "0001_initial"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    LoginThrottle.__table__.create(bind=bind, checkfirst=True)
    AuthAuditEvent.__table__.create(bind=bind, checkfirst=True)
    apply_rls(bind)


def downgrade() -> None:
    bind = op.get_bind()
    AuthAuditEvent.__table__.drop(bind=bind, checkfirst=True)
    LoginThrottle.__table__.drop(bind=bind, checkfirst=True)
