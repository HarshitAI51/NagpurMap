"""Tests for ParkEase Phase 1 Overpass extraction and GeoJSON generation."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import MagicMock

import pytest
import requests

from parkease.config import BoundingBox
from parkease.extraction.overpass_client import OverpassClient, OverpassClientError
from parkease.extraction.road_extractor import RoadExtractor, classify_highway


SAMPLE_OVERPASS_PAYLOAD = {
    "version": 0.6,
    "elements": [
        {"type": "node", "id": 1, "lat": 21.1420, "lon": 79.0820},
        {"type": "node", "id": 2, "lat": 21.1425, "lon": 79.0825},
        {"type": "node", "id": 3, "lat": 21.1430, "lon": 79.0830},
        {"type": "node", "id": 4, "lat": 21.1435, "lon": 79.0835},
        {
            "type": "way",
            "id": 1001,
            "nodes": [1, 2],
            "tags": {"highway": "residential", "name": "Modi No. 1", "oneway": "yes"},
        },
        {
            "type": "way",
            "id": 1002,
            "nodes": [2, 3],
            "tags": {"highway": "unclassified"},  # missing road name
        },
        {
            "type": "way",
            "id": 1003,
            "nodes": [3, 4],
            "tags": {"highway": "service", "service": "alley"},
        },
        {
            "type": "way",
            "id": 1004,
            "nodes": [1, 4],
            "tags": {"highway": "primary", "name": "Wardha Road"},
        },
        {
            "type": "way",
            "id": 1005,
            "nodes": [1, 3],
            "tags": {"highway": "pedestrian", "name": "Market Walk"},
        },
    ],
}


def test_bounding_box_validation() -> None:
    bbox = BoundingBox(south=21.13, west=79.07, north=21.15, east=79.09)
    assert bbox.to_overpass_str() == "21.130000,79.070000,21.150000,79.090000"

    with pytest.raises(ValueError):
        BoundingBox(south=21.15, west=79.07, north=21.13, east=79.09)

    with pytest.raises(ValueError):
        BoundingBox(south=21.13, west=79.09, north=21.15, east=79.07)


def test_classify_highway() -> None:
    assert classify_highway("residential") == "candidate"
    assert classify_highway("living_street") == "candidate"
    assert classify_highway("unclassified") == "candidate"
    assert classify_highway("service") == "service_review"
    assert classify_highway("motorway") == "excluded"
    assert classify_highway("primary") == "excluded"
    assert classify_highway("pedestrian") == "excluded"


def test_overpass_client_caching_and_retry(tmp_path: Path) -> None:
    bbox = BoundingBox(south=21.13, west=79.07, north=21.15, east=79.09)

    rate_limited_resp = MagicMock()
    rate_limited_resp.status_code = 429
    rate_limited_resp.headers = {"Retry-After": "0"}

    ok_resp = MagicMock()
    ok_resp.status_code = 200
    ok_resp.json.return_value = SAMPLE_OVERPASS_PAYLOAD
    ok_resp.raise_for_status.return_value = None

    mock_session = MagicMock(spec=requests.Session)
    mock_session.headers = {}
    mock_session.post.side_effect = [rate_limited_resp, ok_resp]

    client = OverpassClient(
        cache_dir=tmp_path / "raw",
        endpoints=("https://example.org/overpass",),
        max_retries=2,
        backoff_base_seconds=0.01,
        session=mock_session,
    )

    data1, meta1 = client.fetch_roads(bbox=bbox, cache_name="test_area")
    assert meta1["cache_hit"] is False
    assert len(data1["elements"]) == len(SAMPLE_OVERPASS_PAYLOAD["elements"])
    assert mock_session.post.call_count == 2

    # Second call should read from cache without hitting the network
    data2, meta2 = client.fetch_roads(bbox=bbox, cache_name="test_area")
    assert meta2["cache_hit"] is True
    assert mock_session.post.call_count == 2
    assert len(data2["elements"]) == len(SAMPLE_OVERPASS_PAYLOAD["elements"])


def test_overpass_client_raises_after_all_failures(tmp_path: Path) -> None:
    bbox = BoundingBox(south=21.13, west=79.07, north=21.15, east=79.09)
    mock_session = MagicMock(spec=requests.Session)
    mock_session.headers = {}
    mock_session.post.side_effect = requests.Timeout("timed out")

    client = OverpassClient(
        cache_dir=tmp_path / "raw",
        endpoints=("https://ep1.example", "https://ep2.example"),
        max_retries=1,
        backoff_base_seconds=0.01,
        session=mock_session,
    )

    with pytest.raises(OverpassClientError):
        client.fetch_roads(bbox=bbox, cache_name="fail_area")


def test_road_extractor_outputs_clean_geojson_and_report(tmp_path: Path) -> None:
    bbox = BoundingBox(south=21.13, west=79.07, north=21.15, east=79.09)
    client = OverpassClient(cache_dir=tmp_path / "raw")
    extractor = RoadExtractor(client=client, output_dir=tmp_path / "processed")

    result = extractor.process_raw_overpass(
        raw_data=SAMPLE_OVERPASS_PAYLOAD,
        locality_slug="sitabuldi_test",
        locality_name="Sitabuldi Test",
        bbox=bbox,
        fetch_meta={"cache_hit": False, "cache_path": "raw.json"},
    )

    counts = result.report["counts"]
    assert counts["raw_ways_total"] == 5
    assert counts["candidate_features"] == 2
    assert counts["service_review_features"] == 1
    assert counts["excluded_ways"] == 2
    assert counts["candidate_named"] == 1
    assert counts["candidate_unnamed"] == 1

    candidate_geojson = json.loads(result.candidate_geojson_path.read_text(encoding="utf-8"))
    assert candidate_geojson["type"] == "FeatureCollection"
    assert len(candidate_geojson["features"]) == 2

    for feat in candidate_geojson["features"]:
        props = feat["properties"]
        assert feat["geometry"]["type"] == "LineString"
        assert props["length_meters"] > 0
        assert props["verification_status"] == "unverified"
        assert props["osm_id"] in {1001, 1002}
        assert len(props["osm_node_ids"]) == 2

    service_geojson = json.loads(result.service_geojson_path.read_text(encoding="utf-8"))
    assert len(service_geojson["features"]) == 1
    assert service_geojson["features"][0]["properties"]["osm_id"] == 1003
    assert service_geojson["features"][0]["properties"]["review_required"] is True
    assert result.report_md_path.exists()
