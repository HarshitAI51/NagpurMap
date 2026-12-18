"""Central thread-safe occupancy reconciliation and coordination engine."""

from __future__ import annotations

import json
import threading
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Any

from parkease.config import PROCESSED_DATA_DIR
from parkease.occupancy.models import (
    AuditEvent,
    AvailabilityState,
    ClusterAvailability,
    ConfirmationSource,
    PartnerObservation,
    ParkingSession,
    SegmentAvailability,
    utc_now,
)
from parkease.suitability.verification_store import VerificationRecord

if TYPE_CHECKING:
    from parkease.db.repositories import OccupancyRepository, VerificationRepository

AVAILABILITY_COLORS: dict[AvailabilityState, str] = {
    "available": "#16a34a",   # Green
    "full": "#dc2626",        # Red
    "uncertain": "#eab308",   # Yellow
    "unverified": "#64748b",  # Grey
}

SOURCE_RELIABILITY: dict[str, float] = {
    "attendant": 0.95,
    "cctv_authorized": 0.90,
    "shopkeeper": 0.75,
    "driver_app": 0.70,
    "driver_geofence_confirmed": 0.75,
}


class SegmentNotEligibleError(ValueError):
    """Raised when an unverified or zero-capacity segment is used for live occupancy."""


class DuplicateEventError(ValueError):
    """Raised when a duplicate parked or departure event is detected."""


class CapacityExceededError(ValueError):
    """Raised when occupancy would exceed verified segment capacity."""


class OccupancyCoordinator:
    """Thread-safe coordinator reconciling driver sessions and partner observations."""

    def __init__(
        self,
        verification_store: VerificationRepository | None = None,
        state_path: Path = PROCESSED_DATA_DIR / "sitabuldi_occupancy_state.json",
        session_stale_minutes: int = 240,
        session_expire_minutes: int = 480,
        report_fresh_minutes: int = 30,
        conflict_threshold_vehicles: int = 2,
        repository: OccupancyRepository | None = None,
    ) -> None:
        if verification_store is None:
            from parkease.suitability.verification_store import VerificationStore

            verification_store = VerificationStore()
        self.verification_store = verification_store
        self.state_path = Path(state_path)
        self.session_stale_minutes = session_stale_minutes
        self.session_expire_minutes = session_expire_minutes
        self.report_fresh_minutes = report_fresh_minutes
        self.conflict_threshold_vehicles = conflict_threshold_vehicles
        self._repo = repository
        self._lock = threading.RLock()

        self._sessions: dict[str, ParkingSession] = {}
        self._observations: dict[str, list[PartnerObservation]] = {}
        self._seen_obs_keys: set[str] = set()
        self._audit_log: list[AuditEvent] = []
        if self._repo is None:
            self._load_state()

    def _load_state(self) -> None:
        if not self.state_path.exists():
            return
        raw = json.loads(self.state_path.read_text(encoding="utf-8"))
        self._sessions = {
            sid: ParkingSession(**rec)
            for sid, rec in raw.get("sessions", {}).items()
        }
        self._observations = {
            seg_id: [PartnerObservation(**obs) for obs in obs_list]
            for seg_id, obs_list in raw.get("observations", {}).items()
        }
        self._seen_obs_keys = set(raw.get("seen_obs_keys", []))
        self._audit_log = [AuditEvent(**ev) for ev in raw.get("audit_log", [])]

    def _save_state(self) -> None:
        if self._repo is not None:
            return
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "updated_at": utc_now().isoformat(),
            "sessions": {sid: s.model_dump(mode="json") for sid, s in self._sessions.items()},
            "observations": {
                seg_id: [o.model_dump(mode="json") for o in obs_list]
                for seg_id, obs_list in self._observations.items()
            },
            "seen_obs_keys": sorted(self._seen_obs_keys),
            "audit_log": [e.model_dump(mode="json") for e in self._audit_log[-1000:]],
        }
        self.state_path.write_text(
            json.dumps(payload, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )

    def _record_audit(
        self,
        segment_id: str,
        event_type: str,
        source: str,
        details: dict[str, Any] | None = None,
        timestamp: datetime | None = None,
    ) -> None:
        ev = AuditEvent(
            event_id=f"evt_{uuid.uuid4().hex[:10]}",
            segment_id=segment_id,
            event_type=event_type,
            source=source,
            timestamp=timestamp or utc_now(),
            details=details or {},
        )
        if self._repo is not None:
            self._repo.append_audit_event(ev)
        else:
            self._audit_log.append(ev)

    def get_active_sessions(self, segment_id: str) -> list[ParkingSession]:
        """Return active driver-confirmed parking sessions for a segment."""
        with self._lock:
            if self._repo is not None:
                return self._repo.get_active_sessions(segment_id)
            return [
                s
                for s in self._sessions.values()
                if s.segment_id == segment_id and s.session_status == "active"
            ]

    def get_stale_sessions(self, segment_id: str) -> list[ParkingSession]:
        """Return stale_review parking sessions for a segment."""
        with self._lock:
            if self._repo is not None:
                return self._repo.get_stale_sessions(segment_id)
            return [
                s
                for s in self._sessions.values()
                if s.segment_id == segment_id and s.session_status == "stale_review"
            ]

    def get_observations(
        self,
        segment_id: str,
        source: str | None = None,
    ) -> list[PartnerObservation]:
        """Return occupancy observations for a segment, optionally filtered by source."""
        with self._lock:
            if self._repo is not None:
                return self._repo.get_observations(segment_id, source=source)
            obs = list(self._observations.get(segment_id, []))
            if source is not None:
                return [o for o in obs if o.source == source]
            return obs

    def has_observation_key(self, idempotency_key: str) -> bool:
        """Check whether an observation idempotency_key has already been recorded."""
        with self._lock:
            if self._repo is not None:
                return self._repo.has_observation_key(idempotency_key)
            return idempotency_key in self._seen_obs_keys

    def check_eligibility(self, segment_id: str) -> VerificationRecord:
        """Verify segment has legal_parking_permission=True and verified_capacity > 0."""
        rec = self.verification_store.get(segment_id)
        if (
            rec is None
            or rec.suitability_status != "Legally verified"
            or not rec.legal_parking_permission
            or (rec.verified_capacity or 0) <= 0
        ):
            raise SegmentNotEligibleError(
                f"Segment {segment_id!r} is not eligible for live occupancy tracking."
            )
        return rec

    def start_session(
        self,
        segment_id: str,
        user_id: str,
        vehicle_type: str = "car",
        confirmation_source: ConfirmationSource = "driver_app",
        idempotency_key: str | None = None,
        parked_at: datetime | None = None,
    ) -> ParkingSession:
        """Start a parking session with duplicate prevention and capacity enforcement."""
        with self._lock:
            ver = self.check_eligibility(segment_id)
            capacity = int(ver.verified_capacity or 0)
            now = parked_at or utc_now()

            session = ParkingSession(
                session_id=f"sess_{uuid.uuid4().hex[:10]}",
                segment_id=segment_id,
                user_id=user_id,
                vehicle_type=vehicle_type,
                parked_at=now,
                session_status="active",
                confirmation_source=confirmation_source,
                idempotency_key=idempotency_key,
            )

            if self._repo is not None:
                try:
                    created = self._repo.create_session_atomic(session, capacity)
                except DuplicateEventError:
                    self._record_audit(
                        segment_id,
                        "duplicate_rejected",
                        confirmation_source,
                        {"idempotency_key": idempotency_key, "user_id": user_id},
                        now,
                    )
                    raise
                except CapacityExceededError:
                    self._record_audit(
                        segment_id,
                        "capacity_rejected",
                        confirmation_source,
                        {"verified_capacity": capacity},
                        now,
                    )
                    raise
                self._record_audit(
                    segment_id,
                    "session_started",
                    confirmation_source,
                    {"session_id": created.session_id, "vehicle_type": vehicle_type},
                    now,
                )
                return created

            # Duplicate prevention via idempotency key or existing active session for user+segment
            for existing in self._sessions.values():
                if idempotency_key and existing.idempotency_key == idempotency_key:
                    self._record_audit(
                        segment_id,
                        "duplicate_rejected",
                        confirmation_source,
                        {"reason": "idempotency_key", "session_id": existing.session_id},
                        now,
                    )
                    self._save_state()
                    raise DuplicateEventError(
                        f"Duplicate parking event for idempotency_key={idempotency_key!r}"
                    )
                if (
                    existing.segment_id == segment_id
                    and existing.user_id == user_id
                    and existing.session_status == "active"
                ):
                    self._record_audit(
                        segment_id,
                        "duplicate_rejected",
                        confirmation_source,
                        {"reason": "already_active", "session_id": existing.session_id},
                        now,
                    )
                    self._save_state()
                    raise DuplicateEventError(
                        f"User {user_id!r} already has an active session on {segment_id!r}"
                    )

            active_count = sum(
                1
                for s in self._sessions.values()
                if s.segment_id == segment_id and s.session_status == "active"
            )
            if active_count >= capacity:
                self._record_audit(
                    segment_id,
                    "capacity_rejected",
                    confirmation_source,
                    {"active_count": active_count, "verified_capacity": capacity},
                    now,
                )
                self._save_state()
                raise CapacityExceededError(
                    f"Segment {segment_id!r} is at verified capacity ({capacity})."
                )

            self._sessions[session.session_id] = session
            self._record_audit(
                segment_id,
                "session_started",
                confirmation_source,
                {"session_id": session.session_id, "vehicle_type": vehicle_type},
                now,
            )
            self._save_state()
            return session

    def confirm_departure(
        self,
        session_id: str,
        departed_at: datetime | None = None,
    ) -> ParkingSession:
        """Confirm driver departure and free capacity."""
        with self._lock:
            now = departed_at or utc_now()
            if self._repo is not None:
                session = self._repo.depart_session(session_id, now)
                self._record_audit(
                    session.segment_id,
                    "session_departed",
                    session.confirmation_source,
                    {"session_id": session_id},
                    now,
                )
                return session

            session = self._sessions.get(session_id)
            if session is None:
                raise KeyError(f"Session not found: {session_id}")
            if session.session_status == "departed":
                self._record_audit(
                    session.segment_id,
                    "duplicate_departure_rejected",
                    session.confirmation_source,
                    {"session_id": session_id},
                )
                self._save_state()
                raise DuplicateEventError(f"Session {session_id!r} already departed.")

            now = departed_at or utc_now()
            session.departed_at = now
            session.session_status = "departed"
            self._record_audit(
                session.segment_id,
                "session_departed",
                session.confirmation_source,
                {"session_id": session_id},
                now,
            )
            self._save_state()
            return session

    def expire_stale_sessions(self, now: datetime | None = None) -> int:
        """Mark old active sessions as stale_review or expired."""
        with self._lock:
            ref = now or utc_now()
            if self._repo is not None:
                return self._repo.expire_stale_sessions(
                    now=ref,
                    stale_minutes=self.session_stale_minutes,
                    expire_minutes=self.session_expire_minutes,
                )
            changed = 0
            stale_delta = timedelta(minutes=self.session_stale_minutes)
            expire_delta = timedelta(minutes=self.session_expire_minutes)

            for session in self._sessions.values():
                if session.session_status not in {"active", "stale_review"}:
                    continue
                age = ref - session.parked_at
                if age >= expire_delta and session.session_status != "expired":
                    session.session_status = "expired"
                    self._record_audit(
                        session.segment_id,
                        "session_expired",
                        "system",
                        {"session_id": session.session_id},
                        ref,
                    )
                    changed += 1
                elif age >= stale_delta and session.session_status == "active":
                    session.session_status = "stale_review"
                    self._record_audit(
                        session.segment_id,
                        "session_marked_stale",
                        "system",
                        {"session_id": session.session_id},
                        ref,
                    )
                    changed += 1

            if changed:
                self._save_state()
            return changed

    def submit_report(
        self,
        segment_id: str,
        source: str,
        observed_occupied: int,
        confidence: float,
        reporter_id: str,
        observed_at: datetime | None = None,
        notes: str | None = None,
        idempotency_key: str | None = None,
    ) -> PartnerObservation:
        """Record an occupancy observation from shopkeeper, attendant, GPS, or authorized CCTV."""
        with self._lock:
            ver = self.check_eligibility(segment_id)
            capacity = int(ver.verified_capacity or 0)
            now = observed_at or utc_now()

            clamped_occupied = min(max(0, observed_occupied), capacity)
            obs = PartnerObservation(
                observation_id=f"obs_{uuid.uuid4().hex[:10]}",
                segment_id=segment_id,
                source=source,  # type: ignore[arg-type]
                observed_occupied=clamped_occupied,
                confidence=confidence,
                observed_at=now,
                reporter_id=reporter_id,
                notes=notes,
            )
            if self._repo is not None:
                self._repo.add_observation(obs, idempotency_key=idempotency_key)
            else:
                if idempotency_key:
                    self._seen_obs_keys.add(idempotency_key)
                self._observations.setdefault(segment_id, []).append(obs)
            self._record_audit(
                segment_id,
                "partner_report",
                source,
                {
                    "observation_id": obs.observation_id,
                    "raw_observed": observed_occupied,
                    "clamped_observed": clamped_occupied,
                    "confidence": confidence,
                },
                now,
            )
            self._save_state()
            return obs

    def get_segment_availability(
        self,
        segment_id: str,
        now: datetime | None = None,
    ) -> SegmentAvailability:
        """Reconcile active sessions and fresh partner observations into availability."""
        with self._lock:
            ref = now or utc_now()
            try:
                ver = self.check_eligibility(segment_id)
            except SegmentNotEligibleError as exc:
                return SegmentAvailability(
                    segment_id=segment_id,
                    eligible=False,
                    availability_state="unverified",
                    map_color=AVAILABILITY_COLORS["unverified"],
                    confidence=0.0,
                    freshness="unavailable",
                    reason=str(exc),
                )

            self.expire_stale_sessions(now=ref)
            capacity = int(ver.verified_capacity or 0)

            active_sessions = self.get_active_sessions(segment_id)
            stale_sessions = self.get_stale_sessions(segment_id)
            active_count = min(capacity, len(active_sessions))

            all_obs = self.get_observations(segment_id)
            fresh_cutoff = ref - timedelta(minutes=self.report_fresh_minutes)
            fresh_obs = [o for o in all_obs if o.observed_at >= fresh_cutoff]

            timestamps: list[datetime] = [s.parked_at for s in active_sessions] + [
                o.observed_at for o in all_obs
            ]
            last_updated = max(timestamps) if timestamps else None

            # Check for conflicting partner observations
            if len(fresh_obs) >= 2:
                vals = [o.observed_occupied for o in fresh_obs]
                if max(vals) - min(vals) >= self.conflict_threshold_vehicles:
                    return SegmentAvailability(
                        segment_id=segment_id,
                        eligible=True,
                        verified_capacity=capacity,
                        occupied_count=min(capacity, round(sum(vals) / len(vals))),
                        available_count=max(0, capacity - min(capacity, round(sum(vals) / len(vals)))),
                        active_session_count=active_count,
                        availability_state="uncertain",
                        map_color=AVAILABILITY_COLORS["uncertain"],
                        confidence=0.4,
                        freshness="fresh",
                        last_updated=last_updated,
                        reason="Conflicting recent observations from reporting sources.",
                    )

            if fresh_obs:
                # Weighted consensus of fresh partner reports
                weights = [
                    o.confidence * SOURCE_RELIABILITY.get(o.source, 0.7) for o in fresh_obs
                ]
                w_sum = sum(weights) or 1.0
                weighted_obs = round(
                    sum(o.observed_occupied * w for o, w in zip(fresh_obs, weights)) / w_sum
                )
                # Conflict between active driver sessions and partner observation
                if active_count > 0 and abs(weighted_obs - active_count) >= self.conflict_threshold_vehicles:
                    blended = min(capacity, round((weighted_obs + active_count) / 2.0))
                    return SegmentAvailability(
                        segment_id=segment_id,
                        eligible=True,
                        verified_capacity=capacity,
                        occupied_count=blended,
                        available_count=max(0, capacity - blended),
                        active_session_count=active_count,
                        availability_state="uncertain",
                        map_color=AVAILABILITY_COLORS["uncertain"],
                        confidence=0.45,
                        freshness="fresh",
                        last_updated=last_updated,
                        reason="Driver session count conflicts with recent partner observation.",
                    )

                occupied = min(capacity, max(active_count, weighted_obs))
                available = max(0, capacity - occupied)
                avg_conf = round(sum(o.confidence for o in fresh_obs) / len(fresh_obs), 2)
                state: AvailabilityState = "available" if available > 0 else "full"
                return SegmentAvailability(
                    segment_id=segment_id,
                    eligible=True,
                    verified_capacity=capacity,
                    occupied_count=occupied,
                    available_count=available,
                    active_session_count=active_count,
                    availability_state=state,
                    map_color=AVAILABILITY_COLORS[state],
                    confidence=avg_conf,
                    freshness="fresh",
                    last_updated=last_updated,
                    reason="Reconciled from fresh partner observations and active sessions.",
                )

            # No fresh partner observations; check if only stale sessions/reports exist
            if stale_sessions or (all_obs and not fresh_obs and active_count == 0):
                return SegmentAvailability(
                    segment_id=segment_id,
                    eligible=True,
                    verified_capacity=capacity,
                    occupied_count=min(capacity, active_count + len(stale_sessions)),
                    available_count=max(0, capacity - min(capacity, active_count + len(stale_sessions))),
                    active_session_count=active_count,
                    availability_state="uncertain",
                    map_color=AVAILABILITY_COLORS["uncertain"],
                    confidence=0.35,
                    freshness="stale",
                    last_updated=last_updated,
                    reason="Observations or sessions are stale and require fresh confirmation.",
                )

            # Only active confirmed driver sessions (or clean verified 0-occupancy baseline)
            occupied = min(capacity, active_count)
            available = max(0, capacity - occupied)
            state = "available" if available > 0 else "full"
            return SegmentAvailability(
                segment_id=segment_id,
                eligible=True,
                verified_capacity=capacity,
                occupied_count=occupied,
                available_count=available,
                active_session_count=active_count,
                availability_state=state,
                map_color=AVAILABILITY_COLORS[state],
                confidence=0.85 if active_count > 0 else 0.75,
                freshness="fresh",
                last_updated=last_updated or datetime.fromisoformat(ver.updated_at),
                reason="Based on verified capacity and active confirmed driver sessions.",
            )

    def get_cluster_availability(
        self,
        cluster_id: str,
        segment_ids: list[str],
        now: datetime | None = None,
    ) -> ClusterAvailability:
        """Aggregate availability across legally verified segments in a cluster."""
        seg_avails = [self.get_segment_availability(sid, now=now) for sid in segment_ids]
        eligible = [s for s in seg_avails if s.eligible]

        if not eligible:
            return ClusterAvailability(
                cluster_id=cluster_id,
                verified_segment_count=0,
                availability_state="unverified",
                map_color=AVAILABILITY_COLORS["unverified"],
                confidence=0.0,
                segments=seg_avails,
            )

        total_cap = sum(s.verified_capacity or 0 for s in eligible)
        total_occ = sum(s.occupied_count or 0 for s in eligible)
        total_avail = max(0, total_cap - total_occ)
        avg_conf = round(sum(s.confidence for s in eligible) / len(eligible), 2)
        timestamps = [s.last_updated for s in eligible if s.last_updated is not None]
        last_updated = max(timestamps) if timestamps else None

        if any(s.availability_state == "uncertain" for s in eligible) and total_avail == 0:
            state: AvailabilityState = "uncertain"
        elif total_avail > 0:
            state = "available"
        else:
            state = "full"

        return ClusterAvailability(
            cluster_id=cluster_id,
            verified_segment_count=len(eligible),
            total_verified_capacity=total_cap,
            total_occupied_count=total_occ,
            total_available_count=total_avail,
            availability_state=state,
            map_color=AVAILABILITY_COLORS[state],
            confidence=avg_conf,
            last_updated=last_updated,
            segments=seg_avails,
        )

    def get_audit_log(self, segment_id: str | None = None) -> list[AuditEvent]:
        with self._lock:
            if self._repo is not None:
                return self._repo.get_audit_events(segment_id=segment_id)
            if segment_id is None:
                return list(self._audit_log)
            return [e for e in self._audit_log if e.segment_id == segment_id]
