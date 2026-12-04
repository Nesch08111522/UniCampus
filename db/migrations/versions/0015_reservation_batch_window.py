"""Enforce batch validity in the atomic reservation function."""
from __future__ import annotations

from alembic import op

from unifood.persistence.rls import _create_order_reservation_function

revision = "0015_reservation_batch_window"
down_revision = "0014_phase12_reporting"
branch_labels = None
depends_on = None


def upgrade() -> None:
    _create_order_reservation_function(op.get_bind())


def downgrade() -> None:
    raise RuntimeError("Cannot restore reservations outside the batch validity window.")
