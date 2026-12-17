"""Unit and API tests for Phase 5 Roadside Parking Suitability Assessment."""

from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient

from parkease.api.app import create_app
from parkease.suitability.assessor import assess_single_segment, compute_map_color_state
from parkease.suitability.verification_store import VerificationRecord, VerificationStore


def test_osm_alone_never_marks_legally_verified() -> None:
    props = {
        "segment_id": "seg_test_1",
        "highway": "residential",
        "length_meters": 80.0,
        "assignment_status": "assigned",
        "osm_tags": {"highway": "residential", "width": "7.0", "sidewalk": "both"},
    }
    res = assess_single_segment(props=props, start_degree=3, end_degree=3)
    assert res["suitability_status"] == "Candidate for field inspection"
    assert res["legal_parking_permission"] is False
    assert res["verified_capacity"] is None
    assert res["map_color_state"] == "yellow"


def test_missing_width_is_documented_and_never_invented() -> None:
    props = {
        "segment_id": "seg_test_2",
        "highway": "residential",
        "length_meters": 45.0,
        "assignment_status": "assigned",
        "osm_tags": {"highway": "residential"},
    }
    res = assess_single_segment(props=props, start_degree=2, end_degree=2)
    assert res["measured_width_meters"] is None
    assert "width" in res["missing_data_fields"]
    assert "sidewalk_or_footpath" in res["missing_data_fields"]
    assert "osm_parking_tags" in res["missing_data_fields"]
    assert res["score_breakdown"]["width_availability_score"] == 0.0


def test_restricted_and_short_segments_classified_accurately() -> None:
    restricted = assess_single_segment(
        props={
            "segment_id": "seg_rest",
            "highway": "residential",
            "length_meters": 50.0,
            "osm_tags": {"highway": "residential", "access": "private"},
        },
        start_degree=2,
        end_degree=2,
    )
    assert restricted["suitability_status"] == "Restricted"
    assert restricted["map_color_state"] == "red"

    too_short = assess_single_segment(
        props={
            "segment_id": "seg_short",
            "highway": "residential",
            "length_meters": 22.0,
            "osm_tags": {"highway": "residential"},
        },
        start_degree=3,
        end_degree=3,  # 22 - 20 = 2m usable < 8m
    )
    assert too_short["suitability_status"] == "Rejected"
    assert too_short["map_color_state"] == "red"


def test_map_color_state_green_requires_verified_capacity() -> None:
    rec_with_cap = VerificationRecord(
        segment_id="seg_1",
        suitability_status="Legally verified",
        legal_parking_permission=True,
        verified_capacity=6,
        verification_source="Field Survey",
    )
    assert compute_map_color_state("Legally verified", rec_with_cap)[0] == "green"

    rec_zero_cap = VerificationRecord(
        segment_id="seg_1",
        suitability_status="Legally verified",
        legal_parking_permission=True,
        verified_capacity=0,
        verification_source="Field Survey",
    )
    assert compute_map_color_state("Legally verified", rec_zero_cap)[0] == "grey"


def test_verification_store_and_api_workflow(tmp_path: Path) -> None:
    # Create minimal suitability GeoJSON for isolated API test
    suit_path = tmp_path / "sitabuldi_suitability.geojson"
    suit_path.write_text(
        json.dumps(
            {
                "type": "FeatureCollection",
                "features": [
                    {
                        "type": "Feature",
                        "geometry": {
                            "type": "LineString",
                            "coordinates": [[79.08, 21.14], [79.081, 21.14]],
                        },
                        "properties": {
                            "segment_id": "seg_demo_001",
                            "osm_id": 123,
                            "highway": "residential",
                            "length_meters": 65.0,
                            "start_node_degree": 2,
                            "end_node_degree": 2,
                            "assignment_status": "assigned",
                            "osm_tags": {"highway": "residential"},
                            "suitability_status": "Candidate for field inspection",
                            "map_color_state": "yellow",
                        },
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    ver_path = tmp_path / "verifications.json"
    test_app = create_app(suitability_path=suit_path, verifications_path=ver_path)
    client = TestClient(test_app)

    # Reject Legally verified without capacity > 0
    bad_resp = client.post(
        "/api/segments/seg_demo_001/verify",
        json={
            "suitability_status": "Legally verified",
            "legal_parking_permission": True,
            "verified_capacity": 0,
            "verification_source": "NMC Survey",
        },
    )
    assert bad_resp.status_code == 422

    # Valid verification turns segment green
    ok_resp = client.post(
        "/api/segments/seg_demo_001/verify",
        json={
            "suitability_status": "Legally verified",
            "legal_parking_permission": True,
            "vehicle_types_permitted": ["two_wheeler", "car"],
            "verified_capacity": 10,
            "restrictions": "Parallel parking only",
            "verification_source": "NMC Survey Team",
            "verification_date": "2026-12-17",
            "notes": "Verified along east curb",
            "evidence": "photo_001.jpg",
        },
    )
    assert ok_resp.status_code == 200
    assert ok_resp.json()["map_color_state"] == "green"

    # Confirm persisted in summary & segments endpoint
    summary = client.get("/api/suitability/summary").json()
    assert summary["map_state_counts"]["green"] == 1
    assert VerificationStore(ver_path).get("seg_demo_001") is not None
