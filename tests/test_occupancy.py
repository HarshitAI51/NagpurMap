"""Tests for Phase 6 Community-Driven Parking Occupancy Coordination."""

from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from shapely.geometry import LineString

from parkease.api.app import create_app
from parkease.occupancy import (
    CapacityExceededError,
    DuplicateEventError,
    GeofencePing,
    OccupancyCoordinator,
    SegmentNotEligibleError,
    evaluate_geofence_event,
)
from parkease.suitability.verification_store import VerificationRecord, VerificationStore


def _setup_verified_store(tmp_path: Path, segment_id: str = "seg_ver_1", capacity: int = 3) -> VerificationStore:
    store = VerificationStore(tmp_path / "verifications.json")
    store.upsert(
        VerificationRecord(
            segment_id=segment_id,
            suitability_status="Legally verified",
            legal_parking_permission=True,
            vehicle_types_permitted=["car", "two_wheeler"],
            verified_capacity=capacity,
            verification_source="Field Survey Team A",
        )
    )
    return store


def test_only_verified_segments_are_eligible(tmp_path: Path) -> None:
    store = VerificationStore(tmp_path / "verifications.json")
    store.upsert(
        VerificationRecord(
            segment_id="seg_restricted",
            suitability_status="Restricted",
            legal_parking_permission=False,
            verified_capacity=0,
            verification_source="Survey",
        )
    )
    coord = OccupancyCoordinator(verification_store=store, state_path=tmp_path / "state.json")

    with pytest.raises(SegmentNotEligibleError):
        coord.start_session("seg_unverified", "usr_1")

    with pytest.raises(SegmentNotEligibleError):
        coord.start_session("seg_restricted", "usr_1")

    avail = coord.get_segment_availability("seg_unverified")
    assert avail.eligible is False
    assert avail.availability_state == "unverified"
    assert avail.map_color == "#64748b"


def test_duplicate_parked_and_departure_events_rejected(tmp_path: Path) -> None:
    store = _setup_verified_store(tmp_path, "seg_1", capacity=3)
    coord = OccupancyCoordinator(verification_store=store, state_path=tmp_path / "state.json")

    s1 = coord.start_session("seg_1", "usr_hash_a", idempotency_key="req_1")
    with pytest.raises(DuplicateEventError):
        coord.start_session("seg_1", "usr_hash_a", idempotency_key="req_2")
    with pytest.raises(DuplicateEventError):
        coord.start_session("seg_1", "usr_hash_b", idempotency_key="req_1")

    departed = coord.confirm_departure(s1.session_id)
    assert departed.session_status == "departed"
    with pytest.raises(DuplicateEventError):
        coord.confirm_departure(s1.session_id)


def test_capacity_limits_and_concurrent_parking_events(tmp_path: Path) -> None:
    store = _setup_verified_store(tmp_path, "seg_cap2", capacity=2)
    coord = OccupancyCoordinator(verification_store=store, state_path=tmp_path / "state.json")

    def _park(idx: int) -> str:
        try:
            coord.start_session("seg_cap2", f"usr_{idx}")
            return "ok"
        except CapacityExceededError:
            return "full"

    with ThreadPoolExecutor(max_workers=6) as pool:
        results = list(pool.map(_park, range(6)))

    assert results.count("ok") == 2
    assert results.count("full") == 4

    avail = coord.get_segment_availability("seg_cap2")
    assert avail.occupied_count == 2
    assert avail.available_count == 0
    assert avail.availability_state == "full"
    assert avail.map_color == "#dc2626"


def test_stale_reports_and_conflicting_sources_marked_uncertain(tmp_path: Path) -> None:
    store = _setup_verified_store(tmp_path, "seg_rec", capacity=5)
    coord = OccupancyCoordinator(
        verification_store=store,
        state_path=tmp_path / "state.json",
        report_fresh_minutes=30,
        conflict_threshold_vehicles=2,
    )
    now = datetime.now(timezone.utc)

    # Stale observation (2 hours ago) -> uncertain / stale
    coord.submit_report(
        segment_id="seg_rec",
        source="shopkeeper",
        observed_occupied=2,
        confidence=0.8,
        reporter_id="shop_1",
        observed_at=now - timedelta(hours=2),
    )
    stale_avail = coord.get_segment_availability("seg_rec", now=now)
    assert stale_avail.availability_state == "uncertain"
    assert stale_avail.freshness == "stale"
    assert stale_avail.map_color == "#eab308"

    # Two conflicting fresh reports (1 vs 4 occupied) -> uncertain
    coord.submit_report(
        segment_id="seg_rec",
        source="shopkeeper",
        observed_occupied=1,
        confidence=0.75,
        reporter_id="shop_1",
        observed_at=now - timedelta(minutes=2),
    )
    coord.submit_report(
        segment_id="seg_rec",
        source="attendant",
        observed_occupied=4,
        confidence=0.95,
        reporter_id="att_1",
        observed_at=now - timedelta(minutes=1),
    )
    conflict_avail = coord.get_segment_availability("seg_rec", now=now)
    assert conflict_avail.availability_state == "uncertain"
    assert conflict_avail.map_color == "#eab308"

    # Occupancy clamped to verified_capacity even if partner reports > capacity
    coord2 = OccupancyCoordinator(
        verification_store=_setup_verified_store(tmp_path / "sub", "seg_clamp", capacity=3),
        state_path=tmp_path / "sub" / "state.json",
    )
    obs = coord2.submit_report(
        segment_id="seg_clamp",
        source="cctv_authorized",
        observed_occupied=10,
        confidence=0.9,
        reporter_id="cam_1",
        observed_at=now,
    )
    assert obs.observed_occupied == 3
    av2 = coord2.get_segment_availability("seg_clamp", now=now)
    assert av2.occupied_count <= 3


def test_geofence_ignores_noise_traffic_stops_and_intra_zone_movement() -> None:
    seg_geom = LineString([(79.0800, 21.1400), (79.0810, 21.1400)])

    # Unverified segment ignored
    r_unver = evaluate_geofence_event(
        GeofencePing(segment_id="seg_1", lat=21.1400, lon=79.0805, accuracy_meters=5.0, dwell_seconds=60),
        seg_geom,
        segment_eligible=False,
    )
    assert r_unver["action"] == "ignore_unverified"

    # GPS noise (> 25m accuracy) ignored
    r_noise = evaluate_geofence_event(
        GeofencePing(segment_id="seg_1", lat=21.1400, lon=79.0805, accuracy_meters=45.0, dwell_seconds=60),
        seg_geom,
        segment_eligible=True,
    )
    assert r_noise["action"] == "ignore_gps_noise"

    # Traffic signal brief stop (< 45s) ignored
    r_brief = evaluate_geofence_event(
        GeofencePing(segment_id="seg_1", lat=21.1400, lon=79.0805, accuracy_meters=6.0, dwell_seconds=15),
        seg_geom,
        segment_eligible=True,
    )
    assert r_brief["action"] == "ignore_brief_stop"

    # Stationary inside verified zone >= 45s -> prompt parking confirmation
    r_park = evaluate_geofence_event(
        GeofencePing(segment_id="seg_1", lat=21.1400, lon=79.0805, accuracy_meters=6.0, speed_mps=0.1, dwell_seconds=60),
        seg_geom,
        segment_eligible=True,
    )
    assert r_park["action"] == "prompt_parking_confirmation"
    assert r_park["prompt_user"] is True

    # Moving within same zone (25m <= 35m hysteresis) -> not departure
    r_intra = evaluate_geofence_event(
        GeofencePing(
            segment_id="seg_1",
            lat=21.1402,
            lon=79.0805,
            accuracy_meters=5.0,
            previously_parked=True,
        ),
        seg_geom,
        segment_eligible=True,
    )
    assert r_intra["action"] == "stay_in_zone_no_departure"


def test_phase6_fastapi_endpoints_end_to_end(tmp_path: Path) -> None:
    clusters_file = tmp_path / "clusters.geojson"
    segments_file = tmp_path / "segments.geojson"
    suit_file = tmp_path / "suitability.geojson"
    ver_file = tmp_path / "verifications.json"
    occ_file = tmp_path / "occupancy.json"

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
                        "properties": {
                            "cluster_id": "clu_demo",
                            "segment_ids": ["seg_v1", "seg_unv"],
                        },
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
                        "properties": {"segment_id": "seg_v1", "cluster_id": "clu_demo", "assignment_status": "assigned"},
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
            verified_capacity=4,
            verification_source="NMC Survey",
        )
    )

    test_app = create_app(
        clusters_path=clusters_file,
        segments_path=segments_file,
        suitability_path=suit_file,
        verifications_path=ver_file,
        occupancy_state_path=occ_file,
    )
    client = TestClient(test_app)

    # Start session on verified segment
    s_resp = client.post(
        "/api/parking/sessions",
        json={"segment_id": "seg_v1", "user_id": "anon_123", "vehicle_type": "car"},
    )
    assert s_resp.status_code == 200
    session_id = s_resp.json()["session"]["session_id"]
    assert s_resp.json()["availability"]["available_count"] == 3

    # Partner report
    r_resp = client.post(
        "/api/parking/reports",
        json={
            "segment_id": "seg_v1",
            "source": "attendant",
            "observed_occupied": 2,
            "confidence": 0.95,
            "reporter_id": "att_01",
        },
    )
    assert r_resp.status_code == 200
    assert r_resp.json()["availability"]["available_count"] == 2

    # Cluster availability aggregates only verified seg_v1
    c_resp = client.get("/api/parking/clusters/clu_demo/availability")
    assert c_resp.status_code == 200
    assert c_resp.json()["verified_segment_count"] == 1
    assert c_resp.json()["total_verified_capacity"] == 4

    # Departure
    d_resp = client.post(f"/api/parking/sessions/{session_id}/departure")
    assert d_resp.status_code == 200
    assert d_resp.json()["session"]["session_status"] == "departed"
