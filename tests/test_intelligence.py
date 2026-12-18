"""Tests for Phase 7 Probabilistic Parking Intelligence Engine."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from parkease.api.app import app, create_app
from parkease.intelligence import (
    DuplicateObservationError,
    HistoricalDemandModel,
    ProbabilisticOccupancyEstimator,
)
from parkease.occupancy import DuplicateEventError, OccupancyCoordinator
from parkease.suitability.verification_store import VerificationRecord, VerificationStore


def _make_stack(
    tmp_path: Path,
    segment_id: str = "seg_intel_1",
    capacity: int = 6,
) -> tuple[VerificationStore, OccupancyCoordinator, HistoricalDemandModel, ProbabilisticOccupancyEstimator]:
    ver_store = VerificationStore(tmp_path / "verifications.json")
    if capacity > 0:
        ver_store.upsert(
            VerificationRecord(
                segment_id=segment_id,
                suitability_status="Legally verified",
                legal_parking_permission=True,
                verified_capacity=capacity,
                verification_source="NMC Field Survey",
            )
        )
    coord = OccupancyCoordinator(
        verification_store=ver_store,
        state_path=tmp_path / "occupancy.json",
    )
    hist = HistoricalDemandModel(history_path=tmp_path / "history.json")
    est = ProbabilisticOccupancyEstimator(coordinator=coord, historical_model=hist)
    return ver_store, coord, hist, est


def test_unverified_and_zero_capacity_segments_ineligible(tmp_path: Path) -> None:
    ver_store, coord, hist, est = _make_stack(tmp_path, segment_id="seg_zero", capacity=0)
    ver_store.upsert(
        VerificationRecord(
            segment_id="seg_zero",
            suitability_status="Legally verified",
            legal_parking_permission=True,
            verified_capacity=0,
            verification_source="Survey",
        )
    )

    unv = est.estimate_segment("seg_never_verified")
    assert unv.eligible is False
    assert unv.expected_available_spaces is None
    assert unv.prob_at_least_1_available is None

    zero = est.estimate_segment("seg_zero")
    assert zero.eligible is False
    assert zero.expected_available_spaces is None


def test_confirmed_driver_sessions_separate_from_partner_observations(tmp_path: Path) -> None:
    _, coord, _, est = _make_stack(tmp_path, "seg_1", capacity=5)
    now = datetime(2026, 12, 18, 11, 0, tzinfo=timezone.utc)

    # 2 confirmed driver sessions
    coord.start_session("seg_1", "usr_1", parked_at=now - timedelta(minutes=5))
    coord.start_session("seg_1", "usr_2", parked_at=now - timedelta(minutes=3))

    # Shopkeeper & attendant observations (treated as observations, NOT confirmed sessions)
    coord.submit_report(
        segment_id="seg_1",
        source="shopkeeper",
        observed_occupied=3,
        confidence=0.8,
        reporter_id="shop_a",
        observed_at=now - timedelta(minutes=2),
    )
    coord.submit_report(
        segment_id="seg_1",
        source="attendant",
        observed_occupied=3,
        confidence=0.95,
        reporter_id="att_a",
        observed_at=now - timedelta(minutes=1),
    )

    res = est.estimate_segment("seg_1", now=now)
    assert res.eligible is True
    assert res.confirmed_occupied_count == 2  # Strictly driver-confirmed sessions
    assert res.expected_occupied_spaces is not None
    assert res.expected_occupied_spaces >= 2.0
    assert res.expected_occupied_spaces <= 5.0
    assert res.expected_available_spaces == round(5.0 - res.expected_occupied_spaces, 2)
    assert "driver_confirmed_session" in res.evidence_sources_used
    assert "shopkeeper" in res.evidence_sources_used
    assert "attendant" in res.evidence_sources_used
    assert res.historical_prior_status == "insufficient_history"


def test_conflicting_observations_widen_uncertainty_and_lower_confidence(tmp_path: Path) -> None:
    _, coord, _, est = _make_stack(tmp_path, "seg_conf", capacity=6)
    now = datetime(2026, 12, 18, 12, 0, tzinfo=timezone.utc)

    # Agreeing stack for comparison
    _, coord_ok, _, est_ok = _make_stack(tmp_path / "ok", "seg_ok", capacity=6)
    coord_ok.submit_report("seg_ok", "attendant", 2, 0.95, "att_1", observed_at=now)
    coord_ok.submit_report("seg_ok", "shopkeeper", 2, 0.85, "shop_1", observed_at=now)
    ok_res = est_ok.estimate_segment("seg_ok", now=now)

    # Conflicting reports: 1 vs 5 occupied
    coord.submit_report("seg_conf", "shopkeeper", 1, 0.85, "shop_1", observed_at=now)
    coord.submit_report("seg_conf", "attendant", 5, 0.95, "att_1", observed_at=now)
    conf_res = est.estimate_segment("seg_conf", now=now)

    assert conf_res.conflict_detected is True
    assert ok_res.conflict_detected is False
    assert conf_res.confidence_level < ok_res.confidence_level


def test_stale_observations_decay_and_mark_stale(tmp_path: Path) -> None:
    _, coord, _, est = _make_stack(tmp_path, "seg_stale", capacity=6)
    now = datetime(2026, 12, 18, 14, 0, tzinfo=timezone.utc)

    coord.submit_report(
        segment_id="seg_stale",
        source="attendant",
        observed_occupied=6,
        confidence=0.95,
        reporter_id="att_1",
        observed_at=now - timedelta(minutes=90),
    )

    res = est.estimate_segment("seg_stale", now=now)
    assert res.freshness == "stale"
    assert res.evidence_records[0].freshness == "stale"
    assert res.evidence_records[0].decay_weight < 0.1
    # Decayed toward uninformative prior, so expected occupied < 6
    assert res.expected_occupied_spaces is not None
    assert res.expected_occupied_spaces < 5.5


def test_duplicate_events_and_gps_traffic_filtering(tmp_path: Path) -> None:
    _, coord, _, est = _make_stack(tmp_path, "seg_dup", capacity=4)
    now = datetime(2026, 12, 18, 15, 0, tzinfo=timezone.utc)

    # Duplicate driver session rejected by coordinator
    coord.start_session("seg_dup", "usr_x", idempotency_key="k1", parked_at=now)
    with pytest.raises(DuplicateEventError):
        coord.start_session("seg_dup", "usr_y", idempotency_key="k1", parked_at=now)

    # Duplicate partner observation within dedup window collapsed in evidence
    coord.submit_report("seg_dup", "shopkeeper", 2, 0.8, "shop_1", observed_at=now)
    coord.submit_report("seg_dup", "shopkeeper", 2, 0.8, "shop_1", observed_at=now + timedelta(seconds=10))

    # Traffic congestion (moving vehicle / short dwell) ignored by GPS evidence
    ignored_traffic = est.record_gps_evidence(
        segment_id="seg_dup",
        estimated_occupied=4,
        confidence=0.7,
        speed_mps=4.5,
        dwell_seconds=10,
        observed_at=now,
    )
    assert ignored_traffic is None

    # Valid stationary GPS evidence accepted once; duplicate idempotency_key rejected
    accepted = est.record_gps_evidence(
        segment_id="seg_dup",
        estimated_occupied=2,
        confidence=0.7,
        speed_mps=0.1,
        dwell_seconds=90,
        observed_at=now,
        idempotency_key="gps_k1",
    )
    assert accepted is not None
    with pytest.raises(DuplicateObservationError):
        est.record_gps_evidence(
            segment_id="seg_dup",
            estimated_occupied=2,
            confidence=0.7,
            speed_mps=0.1,
            dwell_seconds=90,
            observed_at=now,
            idempotency_key="gps_k1",
        )

    res = est.estimate_segment("seg_dup", now=now)
    shop_records = [e for e in res.evidence_records if e.source_type == "shopkeeper"]
    assert len(shop_records) == 1
    assert res.expected_occupied_spaces is not None
    assert res.expected_occupied_spaces <= 4.0


def test_historical_demand_prior_and_probability_calibration(tmp_path: Path) -> None:
    _, coord, hist, est = _make_stack(tmp_path, "seg_hist", capacity=6)
    friday_18 = datetime(2026, 12, 18, 18, 0, tzinfo=timezone.utc)

    # Missing historical data -> insufficient_history
    no_hist_res = est.estimate_segment("seg_hist", now=friday_18)
    assert no_hist_res.historical_prior_status == "insufficient_history"

    # Add historical Friday 18:00 high-occupancy samples (5/6 occupied)
    for w in range(1, 4):
        hist.add_observation(
            segment_id="seg_hist",
            timestamp=friday_18 - timedelta(weeks=w),
            occupied_count=5,
            verified_capacity=6,
            persist=False,
        )

    hist_res = est.estimate_segment("seg_hist", now=friday_18)
    assert hist_res.historical_prior_status == "available"
    assert hist_res.historical_mean_occupancy_rate == pytest.approx(5 / 6, rel=1e-3)
    assert "historical_pattern" in hist_res.evidence_sources_used

    # Calibration invariants: 0 <= P(>=2) <= P(>=1) <= 1 and E[O] + E[A] == capacity
    assert hist_res.prob_at_least_1_available is not None
    assert hist_res.prob_at_least_2_available is not None
    assert 0.0 <= hist_res.prob_at_least_2_available <= hist_res.prob_at_least_1_available <= 1.0
    assert hist_res.expected_occupied_spaces + hist_res.expected_available_spaces == pytest.approx(6.0, abs=0.05)

    # Fresh low-occupancy attendant report overrides high historical prior
    coord.submit_report("seg_hist", "attendant", 1, 0.95, "att_1", observed_at=friday_18)
    live_res = est.estimate_segment("seg_hist", now=friday_18)
    assert live_res.prob_at_least_1_available > hist_res.prob_at_least_1_available
    assert live_res.prob_at_least_2_available > hist_res.prob_at_least_2_available


def test_sitabuldi_pilot_remains_ineligible_and_api_endpoints_work(tmp_path: Path) -> None:
    # Real pilot app has 0 verified segments
    pilot_client = TestClient(app)
    pilot_summary = pilot_client.get("/api/intelligence/summary").json()
    assert pilot_summary["eligible_segments"] == 0
    assert pilot_summary["estimates_available"] is False

    # Synthetic fixture API test
    clusters_file = tmp_path / "clusters.geojson"
    segments_file = tmp_path / "segments.geojson"
    suit_file = tmp_path / "suitability.geojson"
    ver_file = tmp_path / "verifications.json"
    occ_file = tmp_path / "occupancy.json"
    hist_file = tmp_path / "history.json"

    clusters_file.write_text(
        json.dumps(
            {
                "type": "FeatureCollection",
                "features": [
                    {
                        "type": "Feature",
                        "geometry": {
                            "type": "Polygon",
                            "coordinates": [[[79.08, 21.14], [79.081, 21.14], [79.081, 21.141], [79.08, 21.141], [79.08, 21.14]]],
                        },
                        "properties": {"cluster_id": "clu_1", "segment_ids": ["seg_v1", "seg_u2"]},
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    segments_file.write_text(
        json.dumps(
            {
                "type": "FeatureCollection",
                "features": [
                    {
                        "type": "Feature",
                        "geometry": {"type": "LineString", "coordinates": [[79.08, 21.14], [79.081, 21.14]]},
                        "properties": {"segment_id": "seg_v1", "cluster_id": "clu_1", "assignment_status": "assigned"},
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    suit_file.write_text(segments_file.read_text(encoding="utf-8"), encoding="utf-8")

    VerificationStore(ver_file).upsert(
        VerificationRecord(
            segment_id="seg_v1",
            suitability_status="Legally verified",
            legal_parking_permission=True,
            verified_capacity=5,
            verification_source="NMC Survey",
        )
    )

    test_app = create_app(
        clusters_path=clusters_file,
        segments_path=segments_file,
        suitability_path=suit_file,
        verifications_path=ver_file,
        occupancy_state_path=occ_file,
        history_path=hist_file,
    )
    client = TestClient(test_app)

    client.post("/api/parking/sessions", json={"segment_id": "seg_v1", "user_id": "u1"})
    client.post(
        "/api/parking/reports",
        json={
            "segment_id": "seg_v1",
            "source": "attendant",
            "observed_occupied": 2,
            "confidence": 0.95,
            "reporter_id": "att_1",
        },
    )

    seg_est = client.get("/api/intelligence/segments/seg_v1/estimate").json()
    assert seg_est["eligible"] is True
    assert seg_est["confirmed_occupied_count"] == 1
    assert 0.0 <= seg_est["prob_at_least_2_available"] <= seg_est["prob_at_least_1_available"] <= 1.0

    clu_est = client.get("/api/intelligence/clusters/clu_1/estimate").json()
    assert clu_est["verified_segment_count"] == 1
    assert clu_est["total_verified_capacity"] == 5

    summary = client.get("/api/intelligence/summary").json()
    assert summary["eligible_segments"] == 1
    assert summary["estimates_available"] is True
