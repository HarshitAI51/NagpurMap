"""Administrator field-verification persistence for road segments."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

from parkease.config import PROCESSED_DATA_DIR

SuitabilityStatus = Literal[
    "Candidate for field inspection",
    "Needs more information",
    "Restricted",
    "Legally verified",
    "Rejected",
]


class VerificationRecord(BaseModel):
    """Administrator field-verification record for a single road segment."""

    segment_id: str
    suitability_status: SuitabilityStatus
    legal_parking_permission: bool = False
    vehicle_types_permitted: list[str] = Field(default_factory=list)
    verified_capacity: int | None = Field(default=None, ge=0)
    restrictions: str | None = None
    verification_source: str = Field(..., min_length=1)
    verification_date: str = Field(
        default_factory=lambda: datetime.now(timezone.utc).date().isoformat()
    )
    notes: str | None = None
    evidence: str | None = None
    updated_at: str = Field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat()
    )


class VerificationStore:
    """JSON-backed store for administrator segment verification records."""

    def __init__(
        self,
        store_path: Path = PROCESSED_DATA_DIR / "sitabuldi_verifications.json",
    ) -> None:
        self.store_path = Path(store_path)

    def load_all(self) -> dict[str, VerificationRecord]:
        if not self.store_path.exists():
            return {}
        raw = json.loads(self.store_path.read_text(encoding="utf-8"))
        return {
            sid: VerificationRecord(**rec)
            for sid, rec in raw.get("verifications", {}).items()
        }

    def get(self, segment_id: str) -> VerificationRecord | None:
        return self.load_all().get(segment_id)

    def upsert(self, record: VerificationRecord) -> VerificationRecord:
        records = self.load_all()
        record.updated_at = datetime.now(timezone.utc).isoformat()
        records[record.segment_id] = record
        self.store_path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "updated_at": record.updated_at,
            "count": len(records),
            "verifications": {
                sid: rec.model_dump() for sid, rec in sorted(records.items())
            },
        }
        self.store_path.write_text(
            json.dumps(payload, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )
        return record
