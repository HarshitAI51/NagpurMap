"""Phase 7: Beta-Binomial Bayesian probabilistic parking occupancy estimator."""

from __future__ import annotations

import math
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from pydantic import BaseModel, Field

from parkease.intelligence.historical_demand import HistoricalDemandModel
from parkease.intelligence.models import (
    ClusterIntelligenceEstimate,
    EvidenceRecord,
    SegmentIntelligenceEstimate,
    utc_now,
)
from parkease.occupancy.coordinator import OccupancyCoordinator, SegmentNotEligibleError
from parkease.occupancy.models import FreshnessState

DEFAULT_SOURCE_RELIABILITY: dict[str, float] = {
    "attendant": 0.95,
    "cctv_authorized": 0.90,
    "shopkeeper": 0.75,
    "driver_confirmed_session": 0.92,
    "gps_evidence": 0.65,
    "driver_app": 0.70,
}


class DuplicateObservationError(ValueError):
    """Raised when a duplicate intelligence observation is submitted."""


class EstimatorConfig(BaseModel):
    """Configurable parameters for Bayesian evidence fusion and time decay."""

    source_reliability: dict[str, float] = Field(
        default_factory=lambda: dict(DEFAULT_SOURCE_RELIABILITY)
    )
    half_life_minutes: float = Field(default=20.0, gt=0.0)
    stale_after_minutes: float = Field(default=30.0, gt=0.0)
    dedup_window_seconds: int = Field(default=60, ge=0)
    conflict_spread_threshold: int = Field(default=2, ge=1)


def _log_choose(n: int, k: int) -> float:
    return math.lgamma(n + 1) - math.lgamma(k + 1) - math.lgamma(n - k + 1)


def _log_beta(a: float, b: float) -> float:
    return math.lgamma(a) + math.lgamma(b) - math.lgamma(a + b)


def beta_binomial_pmf(n: int, alpha: float, beta: float) -> list[float]:
    """Compute exact Beta-Binomial PMF P(U = u) for u in 0..n in log space."""
    if n <= 0:
        return [1.0]
    log_b_ab = _log_beta(alpha, beta)
    probs: list[float] = []
    for u in range(n + 1):
        log_p = _log_choose(n, u) + _log_beta(u + alpha, n - u + beta) - log_b_ab
        probs.append(math.exp(log_p))
    total = sum(probs) or 1.0
    return [p / total for p in probs]


class ProbabilisticOccupancyEstimator:
    """Estimates available spaces probabilistically using coordinator + historical + GPS evidence."""

    def __init__(
        self,
        coordinator: OccupancyCoordinator,
        historical_model: HistoricalDemandModel | None = None,
        config: EstimatorConfig | None = None,
    ) -> None:
        self.coordinator = coordinator
        self.historical_model = historical_model or HistoricalDemandModel()
        self.config = config or EstimatorConfig()
        self._gps_evidence: dict[str, list[EvidenceRecord]] = {}
        self._seen_keys: set[str] = set()

    def record_gps_evidence(
        self,
        segment_id: str,
        estimated_occupied: int,
        confidence: float,
        speed_mps: float = 0.0,
        dwell_seconds: int = 60,
        observed_at: datetime | None = None,
        idempotency_key: str | None = None,
    ) -> EvidenceRecord | None:
        """Record GPS-derived zone occupancy evidence, filtering out traffic congestion."""
        ver = self.coordinator.check_eligibility(segment_id)
        capacity = int(ver.verified_capacity or 0)
        now = observed_at or utc_now()

        # Do not count moving traffic / congestion as parking occupancy
        if speed_mps > 0.8 or dwell_seconds < 45:
            return None

        if idempotency_key and self.coordinator.has_observation_key(idempotency_key):
            raise DuplicateObservationError(
                f"Duplicate GPS observation for idempotency_key={idempotency_key!r}"
            )

        obs = self.coordinator.submit_report(
            segment_id=segment_id,
            source="gps_evidence",
            observed_occupied=estimated_occupied,
            confidence=confidence,
            reporter_id="gps_geofence",
            observed_at=now,
            notes=f"speed_mps={speed_mps},dwell_seconds={dwell_seconds}",
            idempotency_key=idempotency_key,
        )
        return EvidenceRecord(
            observation_id=obs.observation_id,
            segment_id=segment_id,
            source_type="gps_evidence",
            observed_at=obs.observed_at,
            reported_occupied_count=obs.observed_occupied,
            event_type="gps_zone_evidence",
            source_confidence=obs.confidence,
            freshness="fresh",
            verification_status="legally_verified",
            idempotency_key=idempotency_key,
        )

    def _compute_decay(self, observed_at: datetime, now: datetime) -> tuple[float, FreshnessState]:
        age_minutes = max(0.0, (now - observed_at).total_seconds() / 60.0)
        decay = math.exp(-math.log(2.0) * age_minutes / self.config.half_life_minutes)
        freshness: FreshnessState = "fresh" if age_minutes <= self.config.stale_after_minutes else "stale"
        return round(decay, 4), freshness

    def _collect_evidence(
        self,
        segment_id: str,
        capacity: int,
        now: datetime,
    ) -> tuple[int, list[EvidenceRecord]]:
        """Gather confirmed sessions, partner observations, and GPS evidence without duplicates."""
        self.coordinator.expire_stale_sessions(now=now)
        records: list[EvidenceRecord] = []

        # 1. Confirmed driver sessions from coordinator (via public interface)
        active_sessions = self.coordinator.get_active_sessions(segment_id)
        confirmed_count = min(capacity, len(active_sessions))
        for sess in active_sessions:
            decay, freshness = self._compute_decay(sess.parked_at, now)
            records.append(
                EvidenceRecord(
                    observation_id=sess.session_id,
                    segment_id=segment_id,
                    source_type="driver_confirmed_session",
                    observed_at=sess.parked_at,
                    reported_occupied_count=1,
                    event_type="driver_parked_session",
                    source_confidence=self.config.source_reliability.get(
                        "driver_confirmed_session", 0.92
                    ),
                    freshness=freshness,
                    verification_status="legally_verified",
                    decay_weight=decay,
                )
            )

        # 2. Partner & GPS observations from coordinator (persisted across restarts)
        raw_obs = self.coordinator.get_observations(segment_id)
        dedup_seen: set[tuple[str, str, int, int]] = set()
        for obs in raw_obs:
            bucket = (
                int(obs.observed_at.timestamp()) // max(1, self.config.dedup_window_seconds)
                if self.config.dedup_window_seconds > 0
                else int(obs.observed_at.timestamp())
            )
            sig = (obs.reporter_id, obs.source, obs.observed_occupied, bucket)
            if sig in dedup_seen:
                continue
            dedup_seen.add(sig)

            decay, freshness = self._compute_decay(obs.observed_at, now)
            ev_type = "gps_zone_evidence" if obs.source == "gps_evidence" else "partner_observation"
            records.append(
                EvidenceRecord(
                    observation_id=obs.observation_id,
                    segment_id=segment_id,
                    source_type=obs.source,  # type: ignore[arg-type]
                    observed_at=obs.observed_at,
                    reported_occupied_count=min(capacity, obs.observed_occupied),
                    event_type=ev_type,
                    source_confidence=obs.confidence,
                    freshness=freshness,
                    verification_status="legally_verified",
                    decay_weight=decay,
                )
            )

        return confirmed_count, records

    def estimate_segment(
        self,
        segment_id: str,
        now: datetime | None = None,
        special_event: str | None = None,
    ) -> SegmentIntelligenceEstimate:
        """Produce a calibrated probabilistic availability estimate for a verified segment."""
        ref = now or utc_now()
        try:
            ver = self.coordinator.check_eligibility(segment_id)
        except SegmentNotEligibleError as exc:
            return SegmentIntelligenceEstimate(
                segment_id=segment_id,
                eligible=False,
                reason=str(exc),
            )

        capacity = int(ver.verified_capacity or 0)
        confirmed_count, evidence = self._collect_evidence(segment_id, capacity, ref)
        remaining_capacity = max(0, capacity - confirmed_count)

        # Historical prior (acts strictly as a prior, never a substitute)
        prior = self.historical_model.get_prior(
            segment_id=segment_id,
            target_time=ref,
            special_event=special_event,
        )
        alpha = prior.alpha_prior
        beta = prior.beta_prior

        # Filter non-session observations for Bayesian update on remaining/total occupancy
        obs_records = [
            e
            for e in evidence
            if e.source_type != "driver_confirmed_session"
            and e.reported_occupied_count is not None
        ]

        conflict_detected = False
        fresh_obs_values = [
            e.reported_occupied_count
            for e in obs_records
            if e.freshness == "fresh" and e.reported_occupied_count is not None
        ]
        if len(fresh_obs_values) >= 2:
            if max(fresh_obs_values) - min(fresh_obs_values) >= self.config.conflict_spread_threshold:
                conflict_detected = True
        if any(v < confirmed_count for v in fresh_obs_values):
            conflict_detected = True

        total_effective_weight = 0.0
        for e in obs_records:
            reliability = self.config.source_reliability.get(e.source_type, 0.70)
            # Effective pseudo-count scaled by capacity and time decay
            weight = reliability * e.source_confidence * e.decay_weight * capacity
            if conflict_detected:
                weight *= 0.5  # Temper evidence under conflict to widen uncertainty
            total_effective_weight += weight

            # Estimate additional unconfirmed occupancy rate in remaining_capacity
            if remaining_capacity > 0 and e.reported_occupied_count is not None:
                unconfirmed_obs = max(0, e.reported_occupied_count - confirmed_count)
                rate = min(1.0, max(0.0, unconfirmed_obs / remaining_capacity))
                alpha += weight * rate
                beta += weight * (1.0 - rate)

        # Compute exact Beta-Binomial predictive distribution over remaining_capacity
        if remaining_capacity == 0:
            exp_occ = float(capacity)
            exp_avail = 0.0
            p_at_least_1 = 0.0
            p_at_least_2 = 0.0
        else:
            pmf_unconfirmed = beta_binomial_pmf(remaining_capacity, alpha, beta)
            exp_unconfirmed = sum(u * p for u, p in enumerate(pmf_unconfirmed))
            exp_occ = round(min(float(capacity), confirmed_count + exp_unconfirmed), 2)
            exp_avail = round(max(0.0, capacity - exp_occ), 2)

            # Available A = remaining_capacity - U
            # A >= 1 <=> U <= remaining_capacity - 1
            p_at_least_1 = round(
                min(1.0, max(0.0, sum(pmf_unconfirmed[:remaining_capacity]))), 4
            )
            p_at_least_2 = (
                round(
                    min(1.0, max(0.0, sum(pmf_unconfirmed[: remaining_capacity - 1]))),
                    4,
                )
                if remaining_capacity >= 2
                else 0.0
            )

        # Freshness & last observation time
        all_times = [e.observed_at for e in evidence]
        last_obs_time = max(all_times) if all_times else None
        if any(e.freshness == "fresh" for e in evidence):
            overall_freshness: FreshnessState = "fresh"
        elif evidence:
            overall_freshness = "stale"
        else:
            overall_freshness = "unavailable"

        # Calibrated confidence level (0..1)
        if not evidence and prior.status == "insufficient_history":
            conf_level = 0.20
        else:
            evidence_strength = 1.0 - math.exp(-total_effective_weight / max(1.0, float(capacity)))
            session_boost = 0.25 if confirmed_count > 0 else 0.0
            hist_boost = 0.10 if prior.status == "available" else 0.0
            raw_conf = 0.25 + 0.65 * evidence_strength + session_boost + hist_boost
            if overall_freshness == "stale":
                raw_conf *= 0.6
            if conflict_detected:
                raw_conf *= 0.65
            conf_level = round(min(0.98, max(0.05, raw_conf)), 3)

        sources_used = sorted({e.source_type for e in evidence})
        if prior.status == "available":
            sources_used.append("historical_pattern")

        if conflict_detected:
            reason = "Conflicting recent observations detected; posterior uncertainty widened."
        elif overall_freshness == "stale":
            reason = "Recent observations are stale; estimate decayed toward prior."
        elif evidence:
            reason = "Bayesian Beta-Binomial fusion of confirmed sessions and live observations."
        elif prior.status == "available":
            reason = "No live observations; estimate relies on historical demand prior."
        else:
            reason = "No live observations or historical data; uninformative prior applied."

        return SegmentIntelligenceEstimate(
            segment_id=segment_id,
            eligible=True,
            verified_capacity=capacity,
            confirmed_occupied_count=confirmed_count,
            expected_occupied_spaces=exp_occ,
            expected_available_spaces=exp_avail,
            prob_at_least_1_available=p_at_least_1,
            prob_at_least_2_available=p_at_least_2,
            confidence_level=conf_level,
            freshness=overall_freshness,
            last_observation_time=last_obs_time,
            evidence_sources_used=sources_used,
            evidence_records=evidence,
            historical_prior_status=prior.status,
            historical_mean_occupancy_rate=prior.mean_occupancy_rate,
            conflict_detected=conflict_detected,
            reason=reason,
        )

    def estimate_cluster(
        self,
        cluster_id: str,
        segment_ids: list[str],
        now: datetime | None = None,
        special_event: str | None = None,
    ) -> ClusterIntelligenceEstimate:
        """Aggregate probabilistic estimates across verified segments in a cluster."""
        seg_estimates = [
            self.estimate_segment(sid, now=now, special_event=special_event)
            for sid in segment_ids
        ]
        eligible = [s for s in seg_estimates if s.eligible]

        if not eligible:
            return ClusterIntelligenceEstimate(
                cluster_id=cluster_id,
                verified_segment_count=0,
                segments=seg_estimates,
            )

        total_cap = sum(s.verified_capacity or 0 for s in eligible)
        total_conf_occ = sum(s.confirmed_occupied_count for s in eligible)
        exp_occ = round(sum(s.expected_occupied_spaces or 0.0 for s in eligible), 2)
        exp_avail = round(sum(s.expected_available_spaces or 0.0 for s in eligible), 2)

        # Assuming conditional independence across segments:
        # P(at least 1 available in cluster) = 1 - prod(1 - p1_i)
        p_none = 1.0
        for s in eligible:
            p1 = s.prob_at_least_1_available or 0.0
            p_none *= (1.0 - p1)
        cluster_p1 = round(min(1.0, max(0.0, 1.0 - p_none)), 4)

        # Approximate P(at least 2 available in cluster) conservatively via max or pairwise
        p_at_most_1 = p_none
        for i, s in enumerate(eligible):
            p1_i = s.prob_at_least_1_available or 0.0
            p2_i = s.prob_at_least_2_available or 0.0
            p_exact_1_i = max(0.0, p1_i - p2_i)
            prod_others_0 = 1.0
            for j, other in enumerate(eligible):
                if i != j:
                    prod_others_0 *= (1.0 - (other.prob_at_least_1_available or 0.0))
            p_at_most_1 += p_exact_1_i * prod_others_0
        cluster_p2 = round(min(cluster_p1, max(0.0, 1.0 - p_at_most_1)), 4)

        avg_conf = round(sum(s.confidence_level for s in eligible) / len(eligible), 3)
        times = [s.last_observation_time for s in eligible if s.last_observation_time is not None]
        sources = sorted({src for s in eligible for src in s.evidence_sources_used})

        return ClusterIntelligenceEstimate(
            cluster_id=cluster_id,
            verified_segment_count=len(eligible),
            total_verified_capacity=total_cap,
            total_confirmed_occupied=total_conf_occ,
            expected_occupied_spaces=exp_occ,
            expected_available_spaces=exp_avail,
            prob_at_least_1_available=cluster_p1,
            prob_at_least_2_available=cluster_p2,
            confidence_level=avg_conf,
            last_observation_time=max(times) if times else None,
            evidence_sources_used=sources,
            segments=seg_estimates,
        )
