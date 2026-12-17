"""Tests for Phase 4 FastAPI map endpoints and Sitabuldi GeoJSON validation."""

from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient
from shapely.geometry import shape

from parkease.api.app import app, create_app
from parkease.api.map_service import VERIFICATION_DISCLAIMER


def test_sitabuldi_map_endpoints_and_relationships() -> None:
    client = TestClient(app)

    summary_resp = client.get("/api/map/summary")
    assert summary_resp.status_code == 200
    summary = summary_resp.json()
    assert summary["total_clusters"] == 30
    assert summary["total_segments"] == 282
    assert summary["assigned_segments"] == 275
    assert summary["unassigned_segments"] == 7
    assert summary["invalid_cluster_geometries"] == 0
    assert summary["invalid_segment_geometries"] == 0
    assert summary["verification_status"] == VERIFICATION_DISCLAIMER

    clusters_resp = client.get("/api/map/clusters")
    assert clusters_resp.status_code == 200
    clusters_fc = clusters_resp.json()
    assert clusters_fc["type"] == "FeatureCollection"
    assert len(clusters_fc["features"]) == 30

    cluster_seg_map: dict[str, set[str]] = {}
    for feat in clusters_fc["features"]:
        props = feat["properties"]
        assert shape(feat["geometry"]).is_valid
        assert props["color"].startswith("#")
        assert props["verification_label"] == VERIFICATION_DISCLAIMER
        assert props["verified_segment_count"] == 0
        for forbidden in ("estimated_capacity", "verified_capacity", "occupied_count", "available_count"):
            assert forbidden not in props
        cluster_seg_map[props["cluster_id"]] = set(props["segment_ids"])

    segments_resp = client.get("/api/map/segments")
    assert segments_resp.status_code == 200
    segments_fc = segments_resp.json()
    assert segments_fc["type"] == "FeatureCollection"
    assert len(segments_fc["features"]) == 282

    for feat in segments_fc["features"]:
        props = feat["properties"]
        assert shape(feat["geometry"]).is_valid
        assert props["verification_status"] == "unverified"
        if props["assignment_status"] == "assigned":
            cid = props["cluster_id"]
            assert cid in cluster_seg_map
            assert props["segment_id"] in cluster_seg_map[cid]
        else:
            assert props["cluster_id"] is None


def test_frontend_index_and_static_assets_served() -> None:
    client = TestClient(app)
    resp = client.get("/")
    assert resp.status_code == 200
    assert "maplibre-gl" in resp.text
    assert VERIFICATION_DISCLAIMER in resp.text

    js_resp = client.get("/static/app.js")
    assert js_resp.status_code == 200
    css_resp = client.get("/static/styles.css")
    assert css_resp.status_code == 200


def test_invalid_geometries_filtered_gracefully(tmp_path: Path) -> None:
    clusters_file = tmp_path / "clusters.geojson"
    segments_file = tmp_path / "segments.geojson"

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
                                    [79.081, 21.14],
                                    [79.081, 21.141],
                                    [79.08, 21.141],
                                    [79.08, 21.14],
                                ]
                            ],
                        },
                        "properties": {
                            "cluster_id": "clu_valid",
                            "segment_ids": ["seg_1"],
                            "verified_segment_count": 0,
                        },
                    },
                    {
                        "type": "Feature",
                        "geometry": {"type": "Polygon", "coordinates": []},
                        "properties": {"cluster_id": "clu_empty", "segment_ids": []},
                    },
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
                        "geometry": {
                            "type": "LineString",
                            "coordinates": [[79.08, 21.14], [79.081, 21.14]],
                        },
                        "properties": {
                            "segment_id": "seg_1",
                            "cluster_id": "clu_valid",
                            "assignment_status": "assigned",
                            "verification_status": "unverified",
                        },
                    }
                ],
            }
        ),
        encoding="utf-8",
    )

    test_app = create_app(clusters_path=clusters_file, segments_path=segments_file)
    client = TestClient(test_app)
    summary = client.get("/api/map/summary").json()
    assert summary["total_clusters"] == 1
    assert summary["invalid_cluster_geometries"] == 1
    assert summary["total_segments"] == 1
