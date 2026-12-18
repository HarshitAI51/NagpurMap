"""Phase 9 End-to-End Integration Tests: Admin Verification -> Driver Availability."""

from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient

from parkease.api.app import create_app


def _create_isolated_app(tmp_path: Path):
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
                            "coordinates": [
                                [
                                    [79.08, 21.14],
                                    [79.082, 21.14],
                                    [79.082, 21.142],
                                    [79.08, 21.142],
                                    [79.08, 21.14],
                                ]
                            ],
                        },
                        "properties": {
                            "cluster_id": "clu_p9",
                            "cluster_name": "Pilot Lane Cluster",
                            "segment_ids": ["seg_p9_1", "seg_p9_unv"],
                            "segment_count": 2,
                            "total_road_length_meters": 120.0,
                            "verified_segment_count": 0,
                        },
                    }
                ],
            }
        ),
        encoding="utf-8",
    )

    seg_features = [
        {
            "type": "Feature",
            "geometry": {
                "type": "LineString",
                "coordinates": [[79.080, 21.140], [79.081, 21.140]],
            },
            "properties": {
                "segment_id": "seg_p9_1",
                "osm_id": 9001,
                "road_name": "Modi Lane Test",
                "highway": "residential",
                "length_meters": 65.0,
                "start_node_degree": 2,
                "end_node_degree": 2,
                "cluster_id": "clu_p9",
                "assignment_status": "assigned",
                "osm_tags": {"highway": "residential"},
                "suitability_status": "Candidate for field inspection",
                "map_color_state": "yellow",
                "map_color": "#eab308",
            },
        },
        {
            "type": "Feature",
            "geometry": {
                "type": "LineString",
                "coordinates": [[79.081, 21.140], [79.082, 21.140]],
            },
            "properties": {
                "segment_id": "seg_p9_unv",
                "osm_id": 9002,
                "road_name": None,
                "highway": "residential",
                "length_meters": 55.0,
                "start_node_degree": 2,
                "end_node_degree": 2,
                "cluster_id": "clu_p9",
                "assignment_status": "assigned",
                "osm_tags": {"highway": "residential"},
                "suitability_status": "Candidate for field inspection",
                "map_color_state": "yellow",
                "map_color": "#eab308",
            },
        },
    ]

    segments_file.write_text(
        json.dumps({"type": "FeatureCollection", "features": seg_features}),
        encoding="utf-8",
    )
    suit_file.write_text(
        json.dumps({"type": "FeatureCollection", "features": seg_features}),
        encoding="utf-8",
    )

    test_app = create_app(
        clusters_path=clusters_file,
        segments_path=segments_file,
        suitability_path=suit_file,
        verifications_path=ver_file,
        occupancy_state_path=occ_file,
        history_path=hist_file,
    )
    return TestClient(test_app)


def test_admin_verification_validation_rejects_inconsistent_legal_status(tmp_path: Path) -> None:
    client = _create_isolated_app(tmp_path)

    # Legally verified with legal_parking_permission=False must be rejected (422)
    resp_no_perm = client.post(
        "/api/segments/seg_p9_1/verify",
        json={
            "suitability_status": "Legally verified",
            "legal_parking_permission": False,
            "verified_capacity": 4,
            "verification_source": "NMC Inspector",
        },
    )
    assert resp_no_perm.status_code == 422

    # Legally verified with verified_capacity=0 must be rejected (422)
    resp_zero_cap = client.post(
        "/api/segments/seg_p9_1/verify",
        json={
            "suitability_status": "Legally verified",
            "legal_parking_permission": True,
            "verified_capacity": 0,
            "verification_source": "NMC Inspector",
        },
    )
    assert resp_zero_cap.status_code == 422


def test_end_to_end_admin_verification_to_driver_availability(tmp_path: Path) -> None:
    client = _create_isolated_app(tmp_path)

    # 1 & 2. Start unverified: driver availability & feed show 0 eligible segments
    feed_before = client.get("/api/driver/feed").json()
    assert feed_before["eligible_segments"] == 0
    assert feed_before["estimates_available"] is False
    seg_before = next(
        f for f in feed_before["segments"]["features"] if f["properties"]["segment_id"] == "seg_p9_1"
    )
    assert seg_before["properties"]["live_availability"] is None

    avail_before = client.get("/api/parking/segments/seg_p9_1/availability").json()
    assert avail_before["eligible"] is False
    assert avail_before["availability_state"] == "unverified"

    # Attempting to park on unverified segment is rejected (403)
    park_denied = client.post(
        "/api/parking/sessions",
        json={"segment_id": "seg_p9_1", "user_id": "drv_browser_1"},
    )
    assert park_denied.status_code == 403

    # 3. Admin verifies seg_p9_1 with legal permission, capacity=2, and evidence
    verify_resp = client.post(
        "/api/segments/seg_p9_1/verify",
        json={
            "suitability_status": "Legally verified",
            "legal_parking_permission": True,
            "vehicle_types_permitted": ["car", "two_wheeler"],
            "verified_capacity": 2,
            "restrictions": "2-hour limit",
            "verification_source": "NMC Survey Team",
            "verification_date": "2026-12-18",
            "evidence": "NMC-SIGN-042.jpg",
            "notes": "Marked curb bays verified",
        },
    )
    assert verify_resp.status_code == 200
    assert verify_resp.json()["map_color_state"] == "green"

    # 4. Suitability API reflects verification & evidence
    suit_segs = client.get("/api/suitability/segments").json()["features"]
    verified_prop = next(
        f["properties"] for f in suit_segs if f["properties"]["segment_id"] == "seg_p9_1"
    )
    assert verified_prop["suitability_status"] == "Legally verified"
    assert verified_prop["legal_parking_permission"] is True
    assert verified_prop["verified_capacity"] == 2
    assert verified_prop["verification_evidence"] == "NMC-SIGN-042.jpg"

    # 5. Occupancy coordinator & driver feed immediately recognize eligibility
    feed_after = client.get("/api/driver/feed").json()
    assert feed_after["eligible_segments"] == 1
    assert feed_after["estimates_available"] is True
    seg_after = next(
        f for f in feed_after["segments"]["features"] if f["properties"]["segment_id"] == "seg_p9_1"
    )
    assert seg_after["properties"]["live_availability"]["available_count"] == 2
    assert seg_after["properties"]["live_availability"]["availability_state"] == "available"

    # 6 & 7. Two distinct browser profiles park; capacity becomes full (0 available)
    s1 = client.post(
        "/api/parking/sessions",
        json={"segment_id": "seg_p9_1", "user_id": "drv_profile_alpha"},
    )
    assert s1.status_code == 200
    assert s1.json()["availability"]["available_count"] == 1
    session_1_id = s1.json()["session"]["session_id"]

    s2 = client.post(
        "/api/parking/sessions",
        json={"segment_id": "seg_p9_1", "user_id": "drv_profile_beta"},
    )
    assert s2.status_code == 200
    assert s2.json()["availability"]["available_count"] == 0
    assert s2.json()["availability"]["availability_state"] == "full"
    assert s2.json()["availability"]["map_color"] == "#dc2626"

    # 8 & 9. Departure frees a space and updates availability
    dep = client.post(f"/api/parking/sessions/{session_1_id}/departure")
    assert dep.status_code == 200
    assert dep.json()["availability"]["available_count"] == 1
    assert dep.json()["availability"]["availability_state"] == "available"

    # 10. Unverified segment seg_p9_unv remains ineligible
    unv_avail = client.get("/api/parking/segments/seg_p9_unv/availability").json()
    assert unv_avail["eligible"] is False
    assert unv_avail["availability_state"] == "unverified"
    unv_feed = next(
        f for f in client.get("/api/driver/feed").json()["segments"]["features"]
        if f["properties"]["segment_id"] == "seg_p9_unv"
    )
    assert unv_feed["properties"]["live_availability"] is None
