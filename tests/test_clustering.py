"""Tests for Phase 3 Automatic Geographical Parking Cluster Generation."""

from __future__ import annotations

import json
from pathlib import Path

import geopandas as gpd
import networkx as nx
from shapely.geometry import LineString, Polygon

from parkease.clustering import ClusteringConfig, ParkingClusterGenerator
from parkease.config import GEOGRAPHIC_CRS


def _build_test_inputs(
    segments: list[dict],
    extra_connector_edges: list[tuple[str, str, float]] | None = None,
) -> tuple[gpd.GeoDataFrame, nx.MultiDiGraph, nx.Graph]:
    gdf = gpd.GeoDataFrame(segments, geometry="geometry", crs=GEOGRAPHIC_CRS)
    cand_graph = nx.MultiDiGraph()
    full_graph = nx.Graph()

    for seg in segments:
        geom = seg["geometry"]
        if geom is None or geom.is_empty or not geom.is_valid:
            continue
        u, v = str(seg["start_node"]), str(seg["end_node"])
        coords = list(geom.coords)
        cand_graph.add_node(u, x=coords[0][0], y=coords[0][1])
        cand_graph.add_node(v, x=coords[-1][0], y=coords[-1][1])
        cand_graph.add_edge(u, v, length_meters=seg["length_meters"])
        full_graph.add_node(u, x=coords[0][0], y=coords[0][1])
        full_graph.add_node(v, x=coords[-1][0], y=coords[-1][1])
        full_graph.add_edge(u, v, length_meters=seg["length_meters"], is_candidate=True)

    for u, v, length_m in extra_connector_edges or []:
        full_graph.add_edge(u, v, length_meters=length_m, is_candidate=False, highway="primary")

    return gdf, cand_graph, full_graph


def test_connected_grouped_and_disconnected_separated(tmp_path: Path) -> None:
    # Component A: 2 connected segments (nodes 1-2-3)
    # Component B: 2 connected segments (nodes 10-11-12) geographically 15m away but disconnected!
    segments = [
        {
            "segment_id": "seg_a1",
            "osm_id": 1,
            "road_name": "Lane A",
            "highway": "residential",
            "length_meters": 60.0,
            "start_node": "1",
            "end_node": "2",
            "geometry": LineString([(79.0800, 21.1400), (79.0805, 21.1400)]),
        },
        {
            "segment_id": "seg_a2",
            "osm_id": 2,
            "road_name": "Lane A",
            "highway": "residential",
            "length_meters": 60.0,
            "start_node": "2",
            "end_node": "3",
            "geometry": LineString([(79.0805, 21.1400), (79.0810, 21.1400)]),
        },
        {
            "segment_id": "seg_b1",
            "osm_id": 3,
            "road_name": "Lane B",
            "highway": "living_street",
            "length_meters": 60.0,
            "start_node": "10",
            "end_node": "11",
            "geometry": LineString([(79.0800, 21.14015), (79.0805, 21.14015)]),
        },
        {
            "segment_id": "seg_b2",
            "osm_id": 4,
            "road_name": "Lane B",
            "highway": "living_street",
            "length_meters": 60.0,
            "start_node": "11",
            "end_node": "12",
            "geometry": LineString([(79.0805, 21.14015), (79.0810, 21.14015)]),
        },
    ]
    gdf, cand_g, full_g = _build_test_inputs(segments)
    gen = ParkingClusterGenerator(ClusteringConfig(min_segments_per_cluster=2))
    res = gen.generate(gdf, cand_g, full_g, output_dir=tmp_path / "p", reports_dir=tmp_path / "r")

    assert res.report["summary"]["total_clusters"] == 2
    assert res.report["summary"]["assigned_segments"] == 4
    assert res.report["summary"]["unassigned_segments"] == 0


def test_major_road_connector_bridges_candidates_without_becoming_candidate(tmp_path: Path) -> None:
    # Two single candidate segments linked by a 40m primary road connector (nodes 2 <-> 3)
    segments = [
        {
            "segment_id": "seg_left",
            "osm_id": 10,
            "road_name": "Side Lane 1",
            "highway": "residential",
            "length_meters": 50.0,
            "start_node": "1",
            "end_node": "2",
            "geometry": LineString([(79.0800, 21.1400), (79.0804, 21.1400)]),
        },
        {
            "segment_id": "seg_right",
            "osm_id": 11,
            "road_name": "Side Lane 2",
            "highway": "residential",
            "length_meters": 50.0,
            "start_node": "3",
            "end_node": "4",
            "geometry": LineString([(79.0807, 21.1400), (79.0811, 21.1400)]),
        },
    ]
    gdf, cand_g, full_g = _build_test_inputs(segments, extra_connector_edges=[("2", "3", 40.0)])
    gen = ParkingClusterGenerator(
        ClusteringConfig(max_connector_distance_meters=100.0, min_segments_per_cluster=2)
    )
    res = gen.generate(gdf, cand_g, full_g, output_dir=tmp_path / "p", reports_dir=tmp_path / "r")

    assert res.report["summary"]["total_clusters"] == 1
    assert res.report["summary"]["assigned_segments"] == 2
    # Major road is NOT in cluster segments
    assert set(res.segments_gdf["segment_id"]) == {"seg_left", "seg_right"}


def test_no_oversized_clusters_no_duplicates_and_stable_ids(tmp_path: Path) -> None:
    # Chain of 10 connected segments; max_segments_per_cluster=4 should split into multiple clusters
    segments = []
    for i in range(10):
        segments.append(
            {
                "segment_id": f"seg_{i:02d}",
                "osm_id": 100 + i,
                "road_name": None,
                "highway": "residential",
                "length_meters": 40.0,
                "start_node": str(i),
                "end_node": str(i + 1),
                "geometry": LineString(
                    [(79.0800 + i * 0.0003, 21.1400), (79.0800 + (i + 1) * 0.0003, 21.1400)]
                ),
            }
        )
    gdf, cand_g, full_g = _build_test_inputs(segments)
    cfg = ClusteringConfig(
        max_segments_per_cluster=4,
        min_segments_per_cluster=2,
        max_cluster_radius_meters=500.0,
    )
    res1 = ParkingClusterGenerator(cfg).generate(
        gdf, cand_g, full_g, output_dir=tmp_path / "p1", reports_dir=tmp_path / "r1"
    )
    res2 = ParkingClusterGenerator(cfg).generate(
        gdf, cand_g, full_g, output_dir=tmp_path / "p2", reports_dir=tmp_path / "r2"
    )

    assert res1.report["summary"]["largest_cluster_segments"] <= 4
    assert res1.report["summary"]["total_clusters"] >= 2

    # No duplicate segment assignment
    all_assigned = [sid for row in res1.clusters_gdf["segment_ids"] for sid in row]
    assert len(all_assigned) == len(set(all_assigned))

    # Stable cluster IDs across runs
    assert list(res1.clusters_gdf["cluster_id"]) == list(res2.clusters_gdf["cluster_id"])


def test_empty_invalid_geometries_and_valid_geojson_schema(tmp_path: Path) -> None:
    segments = [
        {
            "segment_id": "seg_ok1",
            "osm_id": 1,
            "road_name": "Valid 1",
            "highway": "residential",
            "length_meters": 50.0,
            "start_node": "1",
            "end_node": "2",
            "geometry": LineString([(79.0800, 21.1400), (79.0805, 21.1400)]),
        },
        {
            "segment_id": "seg_ok2",
            "osm_id": 2,
            "road_name": "Valid 2",
            "highway": "residential",
            "length_meters": 50.0,
            "start_node": "2",
            "end_node": "3",
            "geometry": LineString([(79.0805, 21.1400), (79.0810, 21.1400)]),
        },
        {
            "segment_id": "seg_empty",
            "osm_id": 3,
            "road_name": "Empty",
            "highway": "residential",
            "length_meters": 0.0,
            "start_node": "4",
            "end_node": "5",
            "geometry": LineString(),
        },
    ]
    gdf, cand_g, full_g = _build_test_inputs(segments)
    res = ParkingClusterGenerator().generate(
        gdf, cand_g, full_g, output_dir=tmp_path / "p", reports_dir=tmp_path / "r"
    )

    assert res.report["summary"]["invalid_segments_dropped"] == 1
    payload = json.loads(res.clusters_geojson_path.read_text(encoding="utf-8"))
    assert payload["type"] == "FeatureCollection"
    assert len(payload["features"]) == 1

    props = payload["features"][0]["properties"]
    required_props = {
        "cluster_id",
        "cluster_name",
        "segment_ids",
        "segment_count",
        "total_road_length_meters",
        "candidate_segment_count",
        "unverified_segment_count",
        "verified_segment_count",
        "connectivity_score",
        "cluster_status",
    }
    assert required_props.issubset(props.keys())
    assert props["verified_segment_count"] == 0
    assert props["cluster_status"] == "unverified_candidate_cluster"
    assert payload["features"][0]["geometry"]["type"] == "Polygon"
