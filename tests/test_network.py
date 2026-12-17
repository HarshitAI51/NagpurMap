"""Tests for Phase 2 Road Network Construction and topological validation."""

from __future__ import annotations

from pathlib import Path

import geopandas as gpd
import networkx as nx
from shapely.geometry import LineString

from parkease.config import GEOGRAPHIC_CRS
from parkease.network import RoadNetworkBuilder


def _make_gdf(rows: list[dict]) -> gpd.GeoDataFrame:
    return gpd.GeoDataFrame(rows, geometry="geometry", crs=GEOGRAPHIC_CRS)


def test_genuine_shared_node_intersection_splits_way(tmp_path: Path) -> None:
    # Way 100 goes W -> E through node 2; Way 200 meets Way 100 at node 2
    gdf = _make_gdf(
        [
            {
                "osm_id": 100,
                "road_name": "Lane A",
                "road_type": "residential",
                "osm_node_ids": [1, 2, 3],
                "oneway": None,
                "bridge": None,
                "tunnel": None,
                "layer": None,
                "osm_tags": {"highway": "residential", "name": "Lane A"},
                "source": "OpenStreetMap / Overpass API",
                "geometry": LineString([(79.080, 21.140), (79.081, 21.140), (79.082, 21.140)]),
            },
            {
                "osm_id": 200,
                "road_name": "Cross B",
                "road_type": "living_street",
                "osm_node_ids": [2, 4],
                "oneway": None,
                "bridge": None,
                "tunnel": None,
                "layer": None,
                "osm_tags": {"highway": "living_street", "name": "Cross B"},
                "source": "OpenStreetMap / Overpass API",
                "geometry": LineString([(79.081, 21.140), (79.081, 21.141)]),
            },
        ]
    )

    builder = RoadNetworkBuilder()
    result = builder.build_from_geodataframe(
        gdf, output_dir=tmp_path / "proc", reports_dir=tmp_path / "rep"
    )

    # Way 100 should split into 2 segments (1->2, 2->3); Way 200 stays 1 segment (2->4)
    assert result.report["summary"]["generated_segment_count"] == 3
    assert result.report["summary"]["graph_node_count"] == 4
    assert result.report["summary"]["weakly_connected_components"] == 1
    assert result.graph.to_undirected().degree("2") == 3


def test_bridge_and_tunnel_avoid_false_intersections(tmp_path: Path) -> None:
    # Two ways cross visually AND even if an OSM node ID were shared across different layers,
    # bridge (layer 1) and tunnel (layer -1) must not merge with ground (layer 0).
    gdf = _make_gdf(
        [
            {
                "osm_id": 301,
                "road_name": "Ground Street",
                "road_type": "residential",
                "osm_node_ids": [10, 11, 12],
                "oneway": None,
                "bridge": None,
                "tunnel": None,
                "layer": "0",
                "osm_tags": {"highway": "residential"},
                "geometry": LineString([(79.080, 21.140), (79.081, 21.140), (79.082, 21.140)]),
            },
            {
                "osm_id": 302,
                "road_name": "Flyover",
                "road_type": "unclassified",
                "osm_node_ids": [20, 11, 21],
                "oneway": "yes",
                "bridge": "yes",
                "tunnel": None,
                "layer": "1",
                "osm_tags": {"highway": "unclassified", "bridge": "yes", "layer": "1"},
                "geometry": LineString([(79.081, 21.139), (79.081, 21.140), (79.081, 21.141)]),
            },
            {
                "osm_id": 303,
                "road_name": "Underpass",
                "road_type": "residential",
                "osm_node_ids": [30, 31],
                "oneway": None,
                "bridge": None,
                "tunnel": "yes",
                "layer": "-1",
                "osm_tags": {"highway": "residential", "tunnel": "yes", "layer": "-1"},
                "geometry": LineString([(79.0805, 21.1395), (79.0805, 21.1405)]),
            },
        ]
    )

    builder = RoadNetworkBuilder()
    result = builder.build_from_geodataframe(
        gdf, output_dir=tmp_path / "proc", reports_dir=tmp_path / "rep"
    )

    # None of the 3 ways should be split into extra segments
    assert result.report["summary"]["generated_segment_count"] == 3
    # All 3 remain disconnected components
    assert result.report["summary"]["weakly_connected_components"] == 3
    assert result.report["topology"]["grade_separated_nodes_avoided"] == 1
    assert result.report["topology"]["unconnected_2d_crossings"] >= 1


def test_oneway_edges_preserve_directionality(tmp_path: Path) -> None:
    gdf = _make_gdf(
        [
            {
                "osm_id": 401,
                "road_name": "OneWay Forward",
                "road_type": "residential",
                "osm_node_ids": [1, 2],
                "oneway": "yes",
                "bridge": None,
                "tunnel": None,
                "layer": None,
                "osm_tags": {"oneway": "yes"},
                "geometry": LineString([(79.080, 21.140), (79.081, 21.140)]),
            },
            {
                "osm_id": 402,
                "road_name": "OneWay Reverse",
                "road_type": "residential",
                "osm_node_ids": [2, 3],
                "oneway": "-1",
                "bridge": None,
                "tunnel": None,
                "layer": None,
                "osm_tags": {"oneway": "-1"},
                "geometry": LineString([(79.081, 21.140), (79.082, 21.140)]),
            },
        ]
    )

    builder = RoadNetworkBuilder()
    result = builder.build_from_geodataframe(
        gdf, output_dir=tmp_path / "proc", reports_dir=tmp_path / "rep"
    )

    g = result.graph
    assert g.has_edge("1", "2")
    assert not g.has_edge("2", "1")
    # Reverse oneway (-1) creates edge 3 -> 2 only
    assert g.has_edge("3", "2")
    assert not g.has_edge("2", "3")
    assert result.report["summary"]["graph_edge_count"] == 2


def test_duplicate_and_zero_length_geometry_handling(tmp_path: Path) -> None:
    gdf = _make_gdf(
        [
            {
                "osm_id": 501,
                "road_name": "Valid Street",
                "road_type": "residential",
                "osm_node_ids": [1, 2],
                "oneway": None,
                "bridge": None,
                "tunnel": None,
                "layer": None,
                "osm_tags": {},
                "geometry": LineString([(79.080, 21.140), (79.081, 21.140)]),
            },
            {
                "osm_id": 502,
                "road_name": "Duplicate Reversed Street",
                "road_type": "residential",
                "osm_node_ids": [2, 1],
                "oneway": None,
                "bridge": None,
                "tunnel": None,
                "layer": None,
                "osm_tags": {},
                "geometry": LineString([(79.081, 21.140), (79.080, 21.140)]),
            },
            {
                "osm_id": 503,
                "road_name": "Zero Length Street",
                "road_type": "residential",
                "osm_node_ids": [3, 4],
                "oneway": None,
                "bridge": None,
                "tunnel": None,
                "layer": None,
                "osm_tags": {},
                "geometry": LineString([(79.082, 21.142), (79.082, 21.142)]),
            },
        ]
    )

    builder = RoadNetworkBuilder()
    result = builder.build_from_geodataframe(
        gdf, output_dir=tmp_path / "proc", reports_dir=tmp_path / "rep"
    )

    s = result.report["summary"]
    assert s["generated_segment_count"] == 1
    assert s["duplicate_geometry_count"] == 1
    assert s["zero_length_count"] == 1


def test_segment_metadata_and_graphml_roundtrip(tmp_path: Path) -> None:
    gdf = _make_gdf(
        [
            {
                "osm_id": 601,
                "road_name": "Main Side Lane",
                "road_type": "unclassified",
                "osm_node_ids": [10, 11],
                "oneway": "no",
                "bridge": None,
                "tunnel": None,
                "layer": None,
                "width": "6",
                "surface": "asphalt",
                "access": "yes",
                "osm_tags": {"highway": "unclassified", "width": "6"},
                "source": "OpenStreetMap / Overpass API",
                "extracted_at": "2026-12-17T06:00:00+00:00",
                "geometry": LineString([(79.080, 21.140), (79.081, 21.141)]),
            },
            {
                "osm_id": 602,
                "road_name": None,
                "road_type": "residential",
                "osm_node_ids": [20, 21],
                "oneway": None,
                "bridge": None,
                "tunnel": None,
                "layer": None,
                "osm_tags": {"highway": "residential"},
                "source": "OpenStreetMap / Overpass API",
                "extracted_at": "2026-12-17T06:00:00+00:00",
                "geometry": LineString([(79.085, 21.145), (79.086, 21.145)]),
            },
        ]
    )

    builder = RoadNetworkBuilder()
    result = builder.build_from_geodataframe(
        gdf, output_dir=tmp_path / "proc", reports_dir=tmp_path / "rep"
    )

    required_cols = {
        "segment_id",
        "osm_id",
        "road_name",
        "highway",
        "length_meters",
        "start_node",
        "end_node",
        "oneway",
        "geometry",
    }
    assert required_cols.issubset(set(result.segments_gdf.columns))
    assert (result.segments_gdf["length_meters"] > 0).all()
    assert result.report["summary"]["weakly_connected_components"] == 2
    assert result.report["topology"]["isolated_component_count"] == 1

    loaded_graph = nx.read_graphml(result.graphml_path)
    assert loaded_graph.number_of_nodes() == 4
    assert loaded_graph.number_of_edges() == 4
