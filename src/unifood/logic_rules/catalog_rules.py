from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from urllib.parse import urlsplit


_TIME_PATTERN = re.compile(r"^(?:[01]\d|2[0-3]):[0-5]\d$")


def can_manage_establishment(
    *,
    role: str,
    principal_tenant_id: str,
    target_tenant_id: str,
    target_establishment_id: str,
    authorized_establishment_ids: Sequence[str],
) -> bool:
    """Authorize only a tenant administrator or an explicitly scoped establishment admin."""
    if not principal_tenant_id or principal_tenant_id != target_tenant_id:
        return False
    if role == "tenant_admin":
        return True
    return role == "establishment_admin" and target_establishment_id in set(
        authorized_establishment_ids
    )


def validate_quantity(quantity: int) -> int:
    """Reject invalid inventory values before persistence; zero means sold out."""
    if isinstance(quantity, bool) or not isinstance(quantity, int):
        raise ValueError("La cantidad debe ser un número entero.")
    if quantity < 0:
        raise ValueError("La cantidad no puede ser negativa.")
    return quantity


def is_sellable(
    *, product_active: bool, product_available: bool, batch_active: bool, quantity: int
) -> bool:
    """Return whether an item may be offered and ordered in its current batch."""
    return (
        product_active
        and product_available
        and batch_active
        and isinstance(quantity, int)
        and not isinstance(quantity, bool)
        and quantity > 0
    )


def validate_opening_hours(hours: Mapping[str, object]) -> dict[str, object]:
    """Validate weekly opening periods in 24-hour HH:MM format (weekday 0–6)."""
    if not isinstance(hours, Mapping):
        raise ValueError("El horario debe ser un objeto por día de la semana.")
    cleaned: dict[str, object] = {}
    for day, periods in hours.items():
        if day not in {str(index) for index in range(7)}:
            raise ValueError("El horario debe usar días entre 0 y 6.")
        if not isinstance(periods, list) or len(periods) > 6:
            raise ValueError("El horario debe contener una lista de periodos por día.")
        normalized: list[dict[str, str]] = []
        spans: list[tuple[int, int]] = []
        for period in periods:
            if not isinstance(period, Mapping):
                raise ValueError("Cada periodo de horario requiere apertura y cierre.")
            opens = period.get("opens")
            closes = period.get("closes")
            if not isinstance(opens, str) or not isinstance(closes, str):
                raise ValueError("Cada periodo de horario requiere apertura y cierre.")
            if not _TIME_PATTERN.fullmatch(opens) or not _TIME_PATTERN.fullmatch(closes):
                raise ValueError("El horario debe usar horas válidas en formato HH:MM.")
            start = int(opens[:2]) * 60 + int(opens[3:])
            end = int(closes[:2]) * 60 + int(closes[3:])
            if end <= start:
                raise ValueError("El cierre del horario debe ser posterior a la apertura.")
            if any(start < prior_end and prior_start < end for prior_start, prior_end in spans):
                raise ValueError("Los periodos de horario no pueden solaparse.")
            spans.append((start, end))
            normalized.append({"opens": opens, "closes": closes})
        cleaned[day] = normalized
    return cleaned


def validate_photo_url(value: str | None) -> str | None:
    """Accept an optional HTTPS image URL; never persist script or insecure schemes."""
    if value is None or not value.strip():
        return None
    normalized = value.strip()
    if len(normalized) > 1000:
        raise ValueError("La dirección de la fotografía supera el límite permitido.")
    parsed = urlsplit(normalized)
    if parsed.scheme.lower() != "https" or not parsed.hostname or parsed.username or parsed.password:
        raise ValueError("La fotografía debe usar una dirección HTTPS válida.")
    return normalized
