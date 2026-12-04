from __future__ import annotations

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field, SecretStr


class ManualPaymentRequest(BaseModel):
    method: Literal["cash", "card_terminal", "other"]
    amount_cents: int = Field(ge=0)
    external_reference: str | None = Field(default=None, max_length=160)


class ManualPaymentRejectionRequest(BaseModel):
    method: Literal["cash", "card_terminal", "other"]
    amount_cents: int = Field(ge=0)
    reason: str = Field(min_length=1, max_length=500)
    external_reference: str | None = Field(default=None, max_length=160)


class ManualRefundRequest(BaseModel):
    reason: str = Field(min_length=1, max_length=500)


class ManualPaymentReconciliationRequest(BaseModel):
    payment_attempt_id: UUID
    outcome: Literal["refund_required", "not_received"]
    reason: str = Field(min_length=1, max_length=500)


class KitchenTransitionRequest(BaseModel):
    next_status: Literal["in_preparation", "ready"]


class PickupValidationRequest(BaseModel):
    credential: SecretStr = Field(min_length=12, max_length=256)


class OperationalOrderLineResponse(BaseModel):
    product_id: UUID
    product_name: str
    quantity: int
    unit_price_cents: int
    line_total_cents: int


class OperationalOrderDetailResponse(BaseModel):
    id: UUID
    public_code: str
    establishment_id: UUID
    channel: Literal["digital", "assisted"]
    status: str
    payment_status: str
    total_cents: int
    reservation_expires_at: datetime
    created_at: datetime
    updated_at: datetime
    delivered_at: datetime | None
    lines: list[OperationalOrderLineResponse]
