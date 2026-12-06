"""Allow authorized cashier cancellation of assisted orders."""
from __future__ import annotations

from alembic import op

from unifood.persistence.rls import _create_reservation_cancel_function

revision = "0016_assisted_order_cancellation"
down_revision = "0015_reservation_batch_window"
branch_labels = None
depends_on = None


def upgrade() -> None:
    _create_reservation_cancel_function(op.get_bind())


def downgrade() -> None:
    raise RuntimeError("No se revierte la cancelación asistida sin una migración de seguridad coordinada.")
