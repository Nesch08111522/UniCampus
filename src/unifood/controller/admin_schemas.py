from __future__ import annotations

from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, EmailStr, Field, StringConstraints, field_validator

from unifood.logic_rules.catalog_rules import validate_opening_hours, validate_photo_url


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class TenantWrite(StrictModel):
    name: Annotated[str, StringConstraints(min_length=2, max_length=160)]
    status: Literal["active", "inactive"] = "active"


class TenantPatch(StrictModel):
    name: Annotated[str, StringConstraints(min_length=2, max_length=160)] | None = None
    status: Literal["active", "inactive"] | None = None


class CampusWrite(StrictModel):
    code: Annotated[str, StringConstraints(min_length=2, max_length=48, pattern=r"^[a-zA-Z0-9]+(?:-[a-zA-Z0-9]+)*$")]
    name: Annotated[str, StringConstraints(min_length=2, max_length=160)]
    is_active: bool = True


class CampusPatch(StrictModel):
    code: Annotated[str, StringConstraints(min_length=2, max_length=48, pattern=r"^[a-zA-Z0-9]+(?:-[a-zA-Z0-9]+)*$")] | None = None
    name: Annotated[str, StringConstraints(min_length=2, max_length=160)] | None = None
    is_active: bool | None = None


class EstablishmentCreate(StrictModel):
    site_id: UUID
    slug: Annotated[str, StringConstraints(min_length=2, max_length=64, pattern=r"^[a-z0-9]+(?:-[a-z0-9]+)*$")]
    name: Annotated[str, StringConstraints(min_length=2, max_length=160)]
    description: Annotated[str, StringConstraints(max_length=1200)] = ""
    contact_email: EmailStr | None = None
    phone: Annotated[str, StringConstraints(max_length=32)] | None = None
    address: Annotated[str, StringConstraints(max_length=300)] = ""
    opening_hours: dict[str, list[dict[str, str]]] = Field(default_factory=dict)

    @field_validator("opening_hours")
    @classmethod
    def validate_hours(cls, value: dict[str, list[dict[str, str]]]) -> dict[str, object]:
        return validate_opening_hours(value)


class EstablishmentPatch(StrictModel):
    name: Annotated[str, StringConstraints(min_length=2, max_length=160)] | None = None
    description: Annotated[str, StringConstraints(max_length=1200)] | None = None
    contact_email: EmailStr | None = None
    phone: Annotated[str, StringConstraints(max_length=32)] | None = None
    address: Annotated[str, StringConstraints(max_length=300)] | None = None
    opening_hours: dict[str, list[dict[str, str]]] | None = None
    is_active: bool | None = None

    @field_validator("opening_hours")
    @classmethod
    def validate_hours(cls, value: dict[str, list[dict[str, str]]] | None) -> dict[str, object] | None:
        return validate_opening_hours(value) if value is not None else None


class CategoryCreate(StrictModel):
    name: Annotated[str, StringConstraints(min_length=1, max_length=80)]


class CategoryPatch(StrictModel):
    name: Annotated[str, StringConstraints(min_length=1, max_length=80)] | None = None
    is_active: bool | None = None


class ProductCreate(StrictModel):
    name: Annotated[str, StringConstraints(min_length=1, max_length=160)]
    description: Annotated[str, StringConstraints(max_length=1200)] = ""
    price_cents: Annotated[int, Field(ge=0, le=100_000_000)]
    category_id: UUID | None = None
    photo_url: Annotated[str, StringConstraints(max_length=1000)] | None = None
    is_available: bool = True

    @field_validator("photo_url")
    @classmethod
    def validate_photo(cls, value: str | None) -> str | None:
        return validate_photo_url(value)


class ProductPatch(StrictModel):
    name: Annotated[str, StringConstraints(min_length=1, max_length=160)] | None = None
    description: Annotated[str, StringConstraints(max_length=1200)] | None = None
    price_cents: Annotated[int, Field(ge=0, le=100_000_000)] | None = None
    category_id: UUID | None = None
    photo_url: Annotated[str, StringConstraints(max_length=1000)] | None = None
    is_active: bool | None = None
    is_available: bool | None = None

    @field_validator("photo_url")
    @classmethod
    def validate_photo(cls, value: str | None) -> str | None:
        return validate_photo_url(value)


class BatchCreate(StrictModel):
    name: Annotated[str, StringConstraints(min_length=1, max_length=120)]
    starts_at: datetime
    ends_at: datetime
    max_orders: Annotated[int, Field(gt=0, le=100_000)] | None = None

    @field_validator("starts_at", "ends_at")
    @classmethod
    def require_aware_datetime(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("La fecha y hora debe incluir una zona horaria explícita.")
        return value

    @field_validator("ends_at")
    @classmethod
    def validate_end(cls, value: datetime, info) -> datetime:
        start = info.data.get("starts_at")
        if start is not None and value <= start:
            raise ValueError("El cierre de la tanda debe ser posterior a su inicio.")
        return value


class BatchPatch(StrictModel):
    name: Annotated[str, StringConstraints(min_length=1, max_length=120)] | None = None
    starts_at: datetime | None = None
    ends_at: datetime | None = None
    max_orders: Annotated[int, Field(gt=0, le=100_000)] | None = None
    is_active: bool | None = None

    @field_validator("starts_at", "ends_at")
    @classmethod
    def require_aware_datetime(cls, value: datetime | None) -> datetime | None:
        if value is not None and (value.tzinfo is None or value.utcoffset() is None):
            raise ValueError("La fecha y hora debe incluir una zona horaria explícita.")
        return value


class BatchInventoryWrite(StrictModel):
    product_id: UUID
    available_quantity: Annotated[int, Field(ge=0, le=100_000)]


class StaffCreate(StrictModel):
    email: EmailStr
    role: Literal["cashier", "kitchen", "delivery", "establishment_admin"]


class StaffPatch(StrictModel):
    is_active: bool
