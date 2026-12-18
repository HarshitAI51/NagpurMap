"""Pydantic data models for Phase 7 Probabilistic Parking Intelligence Engine."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Literal

from pydantic import BaseModel, Field

from parkease.occupancy.models import FreshnessState

EvidenceSourceType = Literal[
    "driver_confirmed_session",
    "shopkeeper",
    "attendant",
    "cctv_authorized",
    "gps_evidence",
    "historical_pattern",
]

HistoryStatus = Literal["available", "insufficient_history"]


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class EvidenceRecord(BaseModel):
    """Normalized evidence record used by the probabilistic occupancy estimator."""

    observation_id: str
    segment_id: str
    source_type: EvidenceSourceType
    observed_at: datetime
    reported_occupied_count: int | None = Field(default=None, ge=0)
    event_type: str = "occupancy_observation"
    source_confidence: float = Field(..., ge=0.0, le=1.0)
    freshness: FreshnessState
    verification_status: str
    decay_weight: float = Field(default=1.0, ge=0.0, le=1.0)
    idempotency_key: str | None = None


class HistoricalPatternRecord(BaseModel):
    """Single historical occupancy sample for a verified segment."""

    segment_id: str
    hour_of_day: int = Field(..., ge=0, le=23)
    day_of_week: int = Field(..., ge=0, le=6, description="0=Monday .. 6=Sunday")
    is_weekend: bool
    special_event: str | None = None
    occupied_count: int = Field(..., ge=0)
    verified_capacity: int = Field(..., gt=0)
    recorded_at: datetime = Field(default_factory=utc_now)


class HistoricalDemandPrior(BaseModel):
    """Calibrated historical prior for a given segment and time context."""

    segment_id: str
    hour_of_day: int
    day_of_week: int
    is_weekend: bool
    special_event: str | None = None
    status: HistoryStatus
    mean_occupancy_rate: float | None = Field(default=None, ge=0.0, le=1.0)
    sample_count: int = 0
    alpha_prior: float = Field(default=1.0, gt=0.0)
    beta_prior: float = Field(default=1.0, gt=0.0)
    match_level: str = "none"


class SegmentIntelligenceEstimate(BaseModel):
    """Probabilistic occupancy & availability estimate for a single road segment."""

    segment_id: str
    eligible: bool
    verified_capacity: int | None = None
    confirmed_occupied_count: int = 0
    expected_occupied_spaces: float | None = None
    expected_available_spaces: float | None = None
    prob_at_least_1_available: float | None = Field(default=None, ge=0.0, le=1.0)
    prob_at_least_2_available: float | None = Field(default=None, ge=0.0, le=1.0)
    confidence_level: float = Field(default=0.0, ge=0.0, le=1.0)
    freshness: FreshnessState = "unavailable"
    last_observation_time: datetime | None = None
    evidence_sources_used: list[str] = Field(default_factory=list)
    evidence_records: list[EvidenceRecord] = Field(default_factory=list)
    historical_prior_status: HistoryStatus = "insufficient_history"
    historical_mean_occupancy_rate: float | None = None
    conflict_detected: bool = False
    reason: str


class ClusterIntelligenceEstimate(BaseModel):
    """Aggregated probabilistic availability estimate across verified segments in a cluster."""

    cluster_id: str
    verified_segment_count: int
    total_verified_capacity: int | None = None
    total_confirmed_occupied: int = 0
    expected_occupied_spaces: float | None = None
    expected_available_spaces: float | None = None
    prob_at_least_1_available: float | None = Field(default=None, ge=0.0, le=1.0)
    prob_at_least_2_available: float | None = Field(default=None, ge=0.0, le=1.0)
    confidence_level: float = Field(default=0.0, ge=0.0, le=1.0)
    last_observation_time: datetime | None = None
    evidence_sources_used: list[str] = Field(default_factory=list)
    segments: list[SegmentIntelligenceEstimate] = Field(default_factory=list)


class IntelligenceSummary(BaseModel):
    """System-wide summary of probabilistic parking intelligence."""

    total_clusters: int
    total_segments: int
    eligible_segments: int
    ineligible_segments: int
    historical_records_count: int
    source_reliability_config: dict[str, float]
    estimates_available: bool
    status_note: str
