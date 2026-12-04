from __future__ import annotations

from typing import Final

INCIDENT_CATEGORIES: Final[frozenset[str]] = frozenset(
    {"missing_item", "product_quality", "service_delay", "payment", "other"}
)
INCIDENT_PRIORITIES: Final[frozenset[str]] = frozenset({"low", "medium", "high", "critical"})
MAX_INCIDENT_DESCRIPTION_LENGTH: Final[int] = 2000


def validate_incident_report(*, category: str, priority: str, description: str) -> str:
    """Validate and normalize a report before it is persisted."""
    if category not in INCIDENT_CATEGORIES:
        raise ValueError("La categoría de incidencia no está permitida.")
    if priority not in INCIDENT_PRIORITIES:
        raise ValueError("La prioridad de incidencia no está permitida.")
    normalized_description = description.strip()
    if not normalized_description:
        raise ValueError("La descripción de incidencia no puede estar vacía.")
    if len(normalized_description) > MAX_INCIDENT_DESCRIPTION_LENGTH:
        raise ValueError("La descripción de incidencia supera el límite permitido.")
    return normalized_description
