from __future__ import annotations

from typing import Literal

from pydantic import BaseModel


class IncidentStatusUpdateRequest(BaseModel):
    status: Literal["open", "resolved"]
