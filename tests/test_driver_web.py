"""Tests for Phase 8 Google Maps Driver Web Application and non-regression of admin dashboard."""

from __future__ import annotations

from fastapi.testclient import TestClient

from parkease.api.app import app


def test_driver_route_and_static_assets_served() -> None:
    client = TestClient(app)

    resp = client.get("/driver")
    assert resp.status_code == 200
    assert "ParkEase Driver" in resp.text
    assert "PENDING FIELD VERIFICATION" in resp.text
    assert "Unavailable — legal verification pending." in resp.text
    assert "Parking capacity has not been verified." in resp.text
    assert "Why is this road not available yet?" in resp.text
    assert "Unnamed local street." in resp.text
    assert 'href="/"' in resp.text
    assert "/driver-static/driver.js" in resp.text

    css_resp = client.get("/driver-static/styles.css")
    assert css_resp.status_code == 200

    js_resp = client.get("/driver-static/driver.js")
    assert js_resp.status_code == 200
    assert "maps.googleapis.com/maps/api/js" in js_resp.text
    assert "TrafficLayer" in js_resp.text
    assert "Unnamed local street." in js_resp.text
    assert "Unavailable — legal verification pending." in js_resp.text
    assert "Parking capacity has not been verified." in js_resp.text


def test_public_config_reads_env_var_without_hardcoding(monkeypatch) -> None:
    client = TestClient(app)

    monkeypatch.delenv("PARKEASE_GOOGLE_MAPS_API_KEY", raising=False)
    empty_resp = client.get("/api/config/public")
    assert empty_resp.status_code == 200
    assert empty_resp.json() == {
        "google_maps_api_key": "",
        "google_maps_configured": False,
    }

    monkeypatch.setenv("PARKEASE_GOOGLE_MAPS_API_KEY", "test_browser_key_123")
    set_resp = client.get("/api/config/public")
    assert set_resp.status_code == 200
    assert set_resp.json() == {
        "google_maps_api_key": "test_browser_key_123",
        "google_maps_configured": True,
    }


def test_existing_admin_dashboard_and_apis_unaffected() -> None:
    client = TestClient(app)

    admin_resp = client.get("/")
    assert admin_resp.status_code == 200
    assert "maplibre-gl" in admin_resp.text

    assert client.get("/static/app.js").status_code == 200
    assert client.get("/api/map/clusters").status_code == 200
    assert client.get("/api/map/segments").status_code == 200
    assert client.get("/api/suitability/segments").status_code == 200
    assert client.get("/api/intelligence/summary").status_code == 200
