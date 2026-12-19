"""Phase 12 Tests: Redesigned Driver Experience & Demo Mode UX."""

from __future__ import annotations

from fastapi.testclient import TestClient

from parkease.api.app import app


def test_driver_ui_contains_redesigned_hierarchy_and_filters() -> None:
    client = TestClient(app)

    resp = client.get("/driver")
    assert resp.status_code == 200
    assert "Discover parking" in resp.text
    assert "Available now" in resp.text
    assert "Other road candidates" in resp.text
    assert "Parking details" in resp.text
    assert "This road has not yet been approved for public parking." in resp.text
    # No repeated "Unavailable — legal verification pending." clutter in HTML
    assert "Unavailable — legal verification pending." not in resp.text

    js_resp = client.get("/driver-static/driver.js")
    assert js_resp.status_code == 200
    assert "DEMO PARKING" in js_resp.text
    assert "available-now-toggle" in js_resp.text
    assert "other-candidates-toggle" in js_resp.text


def test_demo_mode_feed_orders_verified_roads_first_and_actions_work() -> None:
    client = TestClient(app)
    client.post("/api/demo/reset")

    feed = client.get("/api/demo/feed").json()
    assert feed["demo_mode"] is True
    assert feed["eligible_segments"] == 2
    feats = feed["segments"]["features"]
    assert len(feats) == 3

    verified = [f for f in feats if f["properties"]["suitability_status"] == "Legally verified"]
    pending = [f for f in feats if f["properties"]["suitability_status"] != "Legally verified"]
    assert len(verified) == 2
    assert len(pending) == 1
    assert pending[0]["properties"]["live_availability"] is None

    # Confirm Parked decreases demo availability, Departure restores it
    seg_a = next(f for f in verified if f["properties"]["segment_id"] == "demo_seg_a")
    assert seg_a["properties"]["live_availability"]["available_count"] == 4

    park = client.post(
        "/api/demo/parking/sessions",
        json={"segment_id": "demo_seg_a", "user_id": "phase12_test_drv"},
    )
    assert park.status_code == 200
    assert park.json()["availability"]["available_count"] == 3
    sess_id = park.json()["session"]["session_id"]

    dep = client.post(f"/api/demo/parking/sessions/{sess_id}/departure")
    assert dep.status_code == 200
    assert dep.json()["availability"]["available_count"] == 4

    # Unverified demo_seg_c rejects parking
    denied = client.post(
        "/api/demo/parking/sessions",
        json={"segment_id": "demo_seg_c", "user_id": "phase12_test_drv"},
    )
    assert denied.status_code == 403
    client.post("/api/demo/reset")


def test_normal_mode_real_rejected_roads_never_appear_available() -> None:
    client = TestClient(app)
    feed = client.get("/api/driver/feed").json()
    assert feed["eligible_segments"] == 0
    for feat in feed["segments"]["features"]:
        assert feat["properties"]["live_availability"] is None
        assert feat["properties"]["suitability_status"] != "Legally verified"
