from __future__ import annotations

from sqlalchemy import CheckConstraint, UniqueConstraint

from unifood.persistence.models import BatchProduct, Order


def test_order_persists_business_and_payment_states_independently() -> None:
    columns = Order.__table__.c
    assert "status" in columns
    assert "payment_status" in columns
    assert columns.status is not columns.payment_status


def test_order_idempotency_key_is_unique_within_a_tenant() -> None:
    unique_column_sets = {
        tuple(column.name for column in constraint.columns)
        for constraint in Order.__table__.constraints
        if isinstance(constraint, UniqueConstraint)
    }
    assert ("tenant_id", "user_id", "idempotency_key") in unique_column_sets


def test_batch_stock_has_a_database_constraint_against_negative_availability() -> None:
    constraints = [
        constraint
        for constraint in BatchProduct.__table__.constraints
        if isinstance(constraint, CheckConstraint)
    ]
    assert any("available_quantity >= 0" in str(constraint.sqltext) for constraint in constraints)
