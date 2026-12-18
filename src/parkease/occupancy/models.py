"""Pydantic data models for Phase 6 occupancy coordination."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Literal

from pydantic import BaseModel, Field

SessionStatus = Literal["active", "departed", "expired", "stale_review"]
ConfirmationSource = Literal["driver_app", "driver_geofence_confirmed", "attendant", "shopkeeper"]
ReportSource = Literal["shopkeeper", "attendant", "cctv_authorized", "driver_app", "gps_evidence"]
AvailabilityState = Literal["available", "full", "uncertain", "unverified"]
FreshnessState = Literal["fresh", "stale", "unavailable"]


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class ParkingSession(BaseModel):
    """Privacy-preserving driver parking session on a legally verified segment."""

    session_id: str
    segment_id: str
    user_id: str = Field(..., min_length=1, description="Privacy-preserving opaque user ID")
    vehicle_type: str = Field(default="car", min_length=1)
    parked_at: datetime = Field(default_factory=utc_now)
    departed_at: datetime | None = None
    session_status: SessionStatus = "active"
    confirmation_source: ConfirmationSource = "driver_app"
    idempotency_key: str | None = None


class PartnerObservation(BaseModel):
    """Occupancy observation from shopkeeper, attendant, or authorized CCTV."""

    observation_id: str
    segment_id: str
    source: ReportSource
    observed_occupied: int = Field(..., ge=0)
    confidence: float = Field(..., ge=0.0, le=1.0)
    observed_at: datetime = Field(default_factory=utc_now)
    reporter_id: str = Field(..., min_length=1)
    notes: str | None = None


class AuditEvent(BaseModel):
    """Immutable audit log entry for occupancy coordination."""

    event_id: str
    segment_id: str
    event_type: str
    source: str
    timestamp: datetime = Field(default_factory=utc_now)
    details: dict[str, Any] = Field(default_factory=dict)


class SegmentAvailability(BaseModel):
    """Reconciled real-time availability for a road segment."""

    segment_id: str
    eligible: bool
    verified_capacity: int | None = None
    occupied_count: int | None = None
    available_count: int | None = None
    active_session_count: int = 0
    availability_state: AvailabilityState
    map_color: str
    confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    freshness: FreshnessState = "unavailable"
    last_updated: datetime | None = None
    reason: str


class ClusterAvailability(BaseModel):
    """Aggregated availability across legally verified segments in a cluster."""

    cluster_id: str
    verified_segment_count: int
    total_verified_capacity: int | None = None
    total_occupied_count: int | None = None
    total_available_count: int | None = None
    availability_state: AvailabilityState
    map_color: str
    confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    last_updated: datetime | None = None
    segments: list[SegmentAvailability] = Field(default_factory=list)
