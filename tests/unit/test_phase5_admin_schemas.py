from __future__ import annotations

from datetime import datetime

import pytest
from pydantic import ValidationError

from unifood.controller.admin_schemas import BatchCreate, BatchPatch


def test_batch_create_requires_timezone_aware_datetimes() -> None:
    with pytest.raises(ValidationError, match="zona horaria"):
        BatchCreate(
            name="Almuerzo",
            starts_at=datetime(2026, 12, 2, 12, 0),
            ends_at=datetime(2026, 12, 2, 13, 0),
        )


def test_batch_patch_rejects_naive_datetime() -> None:
    with pytest.raises(ValidationError, match="zona horaria"):
        BatchPatch(starts_at=datetime(2026, 12, 2, 12, 0))
