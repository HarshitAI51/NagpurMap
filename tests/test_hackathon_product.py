"""Tests for ParkEase Hackathon UI, /home Landing Page, and Isolated Demo Mode."""

from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient

from parkease.api.app import app, create_app


def test_home_landing_page_and_design_tokens_served() -> None:
    client = TestClient(app)

    home_resp = client.get("/home")
    assert home_resp.status_code == 200
    assert "Parking made simpler. Cities move smarter." in home_resp.text
    assert "SMARTER ROADSIDE PARKING" in home_resp.text
    assert "DEMO — SIMULATED PARKING DATA" in home_resp.text
    assert "30" in home_resp.text
    assert "282" in home_resp.text
    assert "275" in home_resp.text

    assert client.get("/home-static/styles.css").status_code == 200
    assert client.get("/home-static/home.js").status_code == 200
    assert client.get("/home-static/assets/driver-preview.jpg").status_code == 200
    assert client.get("/home-static/assets/admin-preview.jpg").status_code == 200

    tokens_resp = client.get("/design-static/tokens.css")
    assert tokens_resp.status_code == 200


def test_driver_and_admin_pages_serve_redesigned_assets() -> None:
    client = TestClient(app)

    driver_resp = client.get("/driver")
    assert driver_resp.status_code == 200
    assert "Discover parking" in driver_resp.text
    assert "DEMO MODE — SIMULATED PARKING DATA" in driver_resp.text

    admin_resp = client.get("/")
    assert admin_resp.status_code == 200
    assert "maplibre-gl" in admin_resp.text
    assert "ParkEase Admin" in admin_resp.text


def test_demo_mode_workflow_and_isolation_from_real_data(tmp_path: Path) -> None:
    clusters_file = tmp_path / "clusters.geojson"
    segments_file = tmp_path / "segments.geojson"
    suit_file = tmp_path / "suitability.geojson"
    ver_file = tmp_path / "real_verifications.json"
    occ_file = tmp_path / "real_occupancy.json"
    hist_file = tmp_path / "real_history.json"
    demo_dir = tmp_path / "demo"

    clusters_file.write_text(json.dumps({"type": "FeatureCollection", "features": []}), encoding="utf-8")
    segments_file.write_text(json.dumps({"type": "FeatureCollection", "features": []}), encoding="utf-8")
    suit_file.write_text(json.dumps({"type": "FeatureCollection", "features": []}), encoding="utf-8")

    isolated_app = create_app(
        clusters_path=clusters_file,
        segments_path=segments_file,
        suitability_path=suit_file,
        verifications_path=ver_file,
        occupancy_state_path=occ_file,
        history_path=hist_file,
        demo_dir=demo_dir,
    )
    client = TestClient(isolated_app)

    # 1. Initial Demo Feed: 2 verified (demo_seg_a cap=4, demo_seg_b cap=3 with 1 seeded), 1 pending (demo_seg_c)
    feed0 = client.get("/api/demo/feed").json()
    assert feed0["demo_mode"] is True
    assert feed0["eligible_segments"] == 2

    # 2. Admin verifies demo_seg_c inside Demo Mode
    v_resp = client.post(
        "/api/demo/segments/demo_seg_c/verify",
        json={
            "suitability_status": "Legally verified",
            "legal_parking_permission": True,
            "verified_capacity": 2,
            "verification_source": "Demo Admin",
            "evidence": "DEMO-IMG-C",
        },
    )
    assert v_resp.status_code == 200
    assert v_resp.json()["map_color_state"] == "green"

    # Real operational store must remain untouched (0 verified segments)
    real_intel = client.get("/api/intelligence/summary").json()
    assert real_intel["eligible_segments"] == 0
    assert not ver_file.exists()

    # 3. Driver parks on demo_seg_a (capacity 4 -> 3 available)
    p1 = client.post(
        "/api/demo/parking/sessions",
        json={"segment_id": "demo_seg_a", "user_id": "demo_drv_1"},
    )
    assert p1.status_code == 200
    assert p1.json()["availability"]["available_count"] == 3
    sess_id = p1.json()["session"]["session_id"]

    # Second driver sees updated availability (3 available)
    feed1 = client.get("/api/demo/feed").json()
    seg_a = next(f for f in feed1["segments"]["features"] if f["properties"]["segment_id"] == "demo_seg_a")
    assert seg_a["properties"]["live_availability"]["available_count"] == 3

    # 4. Driver departs -> availability returns to 4
    dep = client.post(f"/api/demo/parking/sessions/{sess_id}/departure")
    assert dep.status_code == 200
    assert dep.json()["availability"]["available_count"] == 4

    # 5. Reset Demo restores baseline (2 eligible segments, demo_seg_c back to pending)
    reset_resp = client.post("/api/demo/reset").json()
    assert reset_resp["eligible_segments"] == 2
