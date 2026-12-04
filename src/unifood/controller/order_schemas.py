from __future__ import annotations

from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, Field, field_validator


class OrderLineRequest(BaseModel):
    product_id: UUID
    batch_id: UUID
    quantity: Annotated[int, Field(gt=0, le=30)]


class OrderCreateRequest(BaseModel):
    establishment_id: UUID
    lines: Annotated[list[OrderLineRequest], Field(min_length=1, max_length=20)]


class AssistedOrderCreateRequest(BaseModel):
    lines: Annotated[list[OrderLineRequest], Field(min_length=1, max_length=20)]


class OrderCreateResponse(BaseModel):
    id: str
    public_code: str
    status: str
    payment_status: str
    total_cents: int
    reservation_expires_at: datetime
    pickup_credential: str | None
    replayed: bool


class PickupCredentialResponse(BaseModel):
    credential: str
    qr_data_url: str
    expires_at: datetime


class OrderLineView(BaseModel):
    product_name: str
    quantity: int
    unit_price_cents: int
    line_total_cents: int


class OrderTrackingResponse(BaseModel):
    id: str
    public_code: str
    status: str
    payment_status: str
    total_cents: int
    reservation_expires_at: datetime
    created_at: datetime
    lines: list[OrderLineView]


class OrderIncidentCreateRequest(BaseModel):
    category: Literal["missing_item", "product_quality", "service_delay", "payment", "other"]
    priority: Literal["low", "medium", "high", "critical"]
    description: Annotated[str, Field(min_length=1, max_length=2000)]

    @field_validator("description")
    @classmethod
    def normalize_description(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("La descripción de incidencia no puede estar vacía.")
        return normalized


class OrderIncidentResponse(BaseModel):
    id: UUID
    order_id: UUID
    category: str
    priority: str
    description: str
    status: str
    created_at: datetime
