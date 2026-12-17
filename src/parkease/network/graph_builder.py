"""Phase 2: Construct a topologically valid road network from Phase 1 GeoJSON."""

from __future__ import annotations

import json
import math
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import geopandas as gpd
import networkx as nx
from shapely.geometry import LineString, mapping
from shapely.strtree import STRtree

from parkease.config import GEOGRAPHIC_CRS, METRIC_CRS, PROCESSED_DATA_DIR, REPORTS_DIR


@dataclass
class NetworkBuildResult:
    """Outputs and summary metrics from Phase 2 network construction."""

    segments_geojson_path: Path
    graphml_path: Path
    report_json_path: Path
    report_md_path: Path
    graph: nx.MultiDiGraph
    segments_gdf: gpd.GeoDataFrame
    report: dict[str, Any]


def _is_truthy_tag(value: Any) -> bool:
    if value is None:
        return False
    if isinstance(value, float) and math.isnan(value):
        return False
    text = str(value).strip().lower()
    return text not in {"", "no", "false", "0", "none", "nan"}


def _clean_optional_str(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, float) and math.isnan(value):
        return None
    text = str(value).strip()
    return text if text and text.lower() != "nan" else None


def resolve_effective_layer(row: Any) -> int:
    """Determine vertical grade layer from OSM layer, bridge, and tunnel tags."""
    raw_layer = _clean_optional_str(row.get("layer"))
    if raw_layer is not None:
        try:
            return int(float(raw_layer))
        except ValueError:
            pass
    if _is_truthy_tag(row.get("bridge")):
        return 1
    if _is_truthy_tag(row.get("tunnel")):
        return -1
    return 0


def normalize_oneway(value: Any) -> str:
    """Normalize OSM oneway tag into 'yes', '-1', or 'no'."""
    cleaned = _clean_optional_str(value)
    if cleaned is None:
        return "no"
    lowered = cleaned.lower()
    if lowered in {"yes", "true", "1"}:
        return "yes"
    if lowered in {"-1", "reverse"}:
        return "-1"
    return "no"


def _canonical_geometry_key(line: LineString, precision: int = 3) -> tuple[tuple[float, float], ...]:
    """Return a direction-invariant rounded coordinate tuple for duplicate detection."""
    pts = tuple((round(float(x), precision), round(float(y), precision)) for x, y in line.coords)
    rev = tuple(reversed(pts))
    return pts if pts <= rev else rev


def _node_graph_id(osm_node_id: int, layer: int, multi_layer_nodes: set[int]) -> str:
    """Qualify node ID with layer only when the OSM node spans multiple grade layers."""
    if osm_node_id in multi_layer_nodes:
        return f"{osm_node_id}_L{layer}"
    return str(osm_node_id)


def _format_markdown_report(report: dict[str, Any]) -> str:
    summary = report["summary"]
    topo = report["topology"]
    limitations = report["topology_limitations"]

    lines = [
        "# ParkEase Phase 2 Road Network Construction Report",
        "",
        "## Build Metadata",
        f"- **Input Dataset**: `{report['input_geojson']}`",
        f"- **Geographic CRS**: `{report['geographic_crs']}`",
        f"- **Metric CRS**: `{report['metric_crs']}`",
        f"- **Generated At (UTC)**: `{report['generated_at']}`",
        "",
        "## Summary Metrics",
        f"- **Original Road Feature Count**: {summary['original_feature_count']}",
        f"- **Generated Segment Count**: {summary['generated_segment_count']}",
        f"- **Total Segment Length**: {summary['total_segment_length_km']} km",
        f"- **Graph Nodes**: {summary['graph_node_count']}",
        f"- **Graph Directed Edges**: {summary['graph_edge_count']}",
        f"- **Weakly Connected Components**: {summary['weakly_connected_components']}",
        f"- **Strongly Connected Components**: {summary['strongly_connected_components']}",
        f"- **Invalid Geometries Skipped**: {summary['invalid_geometry_count']}",
        f"- **Zero-Length Geometries Skipped**: {summary['zero_length_count']}",
        f"- **Duplicate Geometries Skipped**: {summary['duplicate_geometry_count']}",
        "",
        "## Topology & Intersection Analysis",
        f"- **Genuine Intersection Nodes (degree >= 3 or multi-way junction)**: {topo['genuine_intersection_nodes']}",
        f"- **Dead-End Nodes (undirected degree == 1)**: {topo['dead_end_nodes']}",
        f"- **One-Way Segments**: {topo['oneway_segment_count']}",
        f"- **Bidirectional Segments**: {topo['bidirectional_segment_count']}",
        f"- **Grade-Separated Shared Nodes Avoided**: {topo['grade_separated_nodes_avoided']}",
        f"- **2D Visual Crossings Without Shared Node (Not Split)**: {topo['unconnected_2d_crossings']}",
        f"- **Largest Weakly Connected Component (nodes / edges)**: "
        f"{topo['largest_wcc_nodes']} nodes ({topo['largest_wcc_share_pct']}%)",
        f"- **Isolated / Disconnected Components**: {topo['isolated_component_count']}",
        "",
        "## Identified Topology Limitations",
    ]
    for item in limitations:
        lines.append(f"- {item}")

    return "\n".join(lines) + "\n"


class RoadNetworkBuilder:
    """Builds a split, topologically validated NetworkX road graph from Phase 1 GeoJSON."""

    def __init__(
        self,
        geographic_crs: str = GEOGRAPHIC_CRS,
        metric_crs: str = METRIC_CRS,
    ) -> None:
        self.geographic_crs = geographic_crs
        self.metric_crs = metric_crs

    def build_from_geojson(
        self,
        input_geojson_path: Path,
        output_dir: Path = PROCESSED_DATA_DIR,
        reports_dir: Path = REPORTS_DIR,
    ) -> NetworkBuildResult:
        """Load Phase 1 GeoJSON, split at genuine intersections, and export Phase 2 artifacts."""
        input_path = Path(input_geojson_path)
        gdf_geo = gpd.read_file(input_path)
        if gdf_geo.crs is None:
            gdf_geo = gdf_geo.set_crs(self.geographic_crs)
        elif str(gdf_geo.crs) != self.geographic_crs:
            gdf_geo = gdf_geo.to_crs(self.geographic_crs)

        return self.build_from_geodataframe(
            gdf_geo=gdf_geo,
            input_source=str(input_path),
            output_dir=output_dir,
            reports_dir=reports_dir,
        )

    def build_from_geodataframe(
        self,
        gdf_geo: gpd.GeoDataFrame,
        input_source: str = "in_memory_geodataframe",
        output_dir: Path = PROCESSED_DATA_DIR,
        reports_dir: Path = REPORTS_DIR,
    ) -> NetworkBuildResult:
        """Construct road segments and NetworkX MultiDiGraph from a WGS84 GeoDataFrame."""
        output_dir = Path(output_dir)
        reports_dir = Path(reports_dir)
        output_dir.mkdir(parents=True, exist_ok=True)
        reports_dir.mkdir(parents=True, exist_ok=True)

        if gdf_geo.crs is None:
            gdf_geo = gdf_geo.set_crs(self.geographic_crs)
        elif str(gdf_geo.crs) != self.geographic_crs:
            gdf_geo = gdf_geo.to_crs(self.geographic_crs)

        gdf_metric = gdf_geo.to_crs(self.metric_crs)
        original_count = len(gdf_geo)

        valid_ways: list[dict[str, Any]] = []
        invalid_geometry_count = 0
        zero_length_count = 0

        # Track (osm_node_id, layer) -> set of way indices, and osm_node_id -> set of layers
        node_layer_ways: dict[tuple[int, int], set[int]] = defaultdict(set)
        node_layers: dict[int, set[int]] = defaultdict(set)

        for idx in range(original_count):
            row_geo = gdf_geo.iloc[idx]
            row_metric = gdf_metric.iloc[idx]
            geom_geo = row_geo.geometry
            geom_metric = row_metric.geometry

            if (
                geom_geo is None
                or geom_metric is None
                or geom_geo.is_empty
                or geom_metric.is_empty
                or geom_geo.geom_type != "LineString"
            ):
                invalid_geometry_count += 1
                continue

            if float(geom_metric.length) <= 1e-6:
                zero_length_count += 1
                continue

            if not geom_geo.is_valid or not geom_metric.is_valid:
                invalid_geometry_count += 1
                continue

            raw_nodes = row_geo.get("osm_node_ids")
            coords_geo = list(geom_geo.coords)
            coords_metric = list(geom_metric.coords)

            if raw_nodes is None or len(raw_nodes) != len(coords_geo):
                invalid_geometry_count += 1
                continue

            node_ids = [int(nid) for nid in raw_nodes]
            layer = resolve_effective_layer(row_geo)
            way_idx = len(valid_ways)

            for nid in node_ids:
                node_layer_ways[(nid, layer)].add(way_idx)
                node_layers[nid].add(layer)

            valid_ways.append(
                {
                    "row": row_geo,
                    "coords_geo": coords_geo,
                    "coords_metric": coords_metric,
                    "node_ids": node_ids,
                    "layer": layer,
                    "geom_metric": geom_metric,
                }
            )

        multi_layer_nodes = {nid for nid, layers in node_layers.items() if len(layers) > 1}

        # Count 2D geometric crossings between ways that do NOT share an OSM node
        unconnected_2d_crossings = self._count_unconnected_crossings(valid_ways)

        graph = nx.MultiDiGraph()
        graph.graph["crs"] = self.geographic_crs
        graph.graph["metric_crs"] = self.metric_crs

        seen_segment_geoms: set[tuple[tuple[float, float], ...]] = set()
        duplicate_geometry_count = 0
        segment_features: list[dict[str, Any]] = []
        segment_records: list[dict[str, Any]] = []

        for way in valid_ways:
            row = way["row"]
            node_ids: list[int] = way["node_ids"]
            coords_geo = way["coords_geo"]
            coords_metric = way["coords_metric"]
            layer: int = way["layer"]

            # Count occurrences within the same way to catch self-intersections/loops
            in_way_counts = Counter(node_ids)

            split_indices = [0]
            for i in range(1, len(node_ids) - 1):
                nid = node_ids[i]
                is_shared_junction = len(node_layer_ways[(nid, layer)]) >= 2
                is_self_intersection = in_way_counts[nid] >= 2
                if is_shared_junction or is_self_intersection:
                    split_indices.append(i)
            split_indices.append(len(node_ids) - 1)

            osm_id = int(row["osm_id"])
            road_name = _clean_optional_str(row.get("road_name"))
            highway = str(row.get("road_type") or row.get("highway") or "unknown")
            oneway = normalize_oneway(row.get("oneway"))
            bridge = _clean_optional_str(row.get("bridge"))
            tunnel = _clean_optional_str(row.get("tunnel"))
            layer_tag = _clean_optional_str(row.get("layer"))

            osm_tags = row.get("osm_tags")
            if not isinstance(osm_tags, dict):
                osm_tags = {}

            for seg_idx, (start_i, end_i) in enumerate(zip(split_indices[:-1], split_indices[1:]), start=1):
                if end_i <= start_i:
                    continue

                seg_coords_geo = coords_geo[start_i : end_i + 1]
                seg_coords_metric = coords_metric[start_i : end_i + 1]
                seg_node_ids = node_ids[start_i : end_i + 1]

                seg_line_metric = LineString(seg_coords_metric)
                length_m = round(float(seg_line_metric.length), 2)
                if length_m <= 0.0 or seg_line_metric.length <= 1e-6:
                    zero_length_count += 1
                    continue

                geom_key = _canonical_geometry_key(seg_line_metric)
                if geom_key in seen_segment_geoms:
                    duplicate_geometry_count += 1
                    continue
                seen_segment_geoms.add(geom_key)

                seg_line_geo = LineString(seg_coords_geo)
                start_node = _node_graph_id(seg_node_ids[0], layer, multi_layer_nodes)
                end_node = _node_graph_id(seg_node_ids[-1], layer, multi_layer_nodes)
                segment_id = f"seg_{osm_id}_{seg_idx:03d}"

                # Add nodes with geographic and metric coordinates
                for nid_str, nid_int, pt_geo, pt_met in (
                    (start_node, seg_node_ids[0], seg_coords_geo[0], seg_coords_metric[0]),
                    (end_node, seg_node_ids[-1], seg_coords_geo[-1], seg_coords_metric[-1]),
                ):
                    if nid_str not in graph:
                        graph.add_node(
                            nid_str,
                            osm_node_id=int(nid_int),
                            layer=int(layer),
                            x=float(pt_geo[0]),
                            y=float(pt_geo[1]),
                            x_metric=float(pt_met[0]),
                            y_metric=float(pt_met[1]),
                        )

                edge_attrs = {
                    "segment_id": segment_id,
                    "osm_id": osm_id,
                    "road_name": road_name or "",
                    "highway": highway,
                    "length_meters": length_m,
                    "oneway": oneway,
                    "layer": layer,
                }
                if oneway == "yes":
                    graph.add_edge(start_node, end_node, direction="forward", **edge_attrs)
                elif oneway == "-1":
                    graph.add_edge(end_node, start_node, direction="reverse", **edge_attrs)
                else:
                    graph.add_edge(start_node, end_node, direction="forward", **edge_attrs)
                    graph.add_edge(end_node, start_node, direction="reverse", **edge_attrs)

                props = {
                    "segment_id": segment_id,
                    "osm_id": osm_id,
                    "road_name": road_name,
                    "highway": highway,
                    "length_meters": length_m,
                    "start_node": start_node,
                    "end_node": end_node,
                    "oneway": oneway,
                    "segment_index": seg_idx,
                    "osm_type": _clean_optional_str(row.get("osm_type")) or "way",
                    "osm_node_ids": seg_node_ids,
                    "bridge": bridge,
                    "tunnel": tunnel,
                    "layer": layer_tag,
                    "effective_layer": layer,
                    "width": _clean_optional_str(row.get("width")),
                    "surface": _clean_optional_str(row.get("surface")),
                    "access": _clean_optional_str(row.get("access")),
                    "osm_tags": osm_tags,
                    "source": _clean_optional_str(row.get("source")) or "OpenStreetMap / Overpass API",
                    "extracted_at": _clean_optional_str(row.get("extracted_at")),
                }
                segment_features.append(
                    {
                        "type": "Feature",
                        "geometry": mapping(seg_line_geo),
                        "properties": props,
                    }
                )
                segment_records.append({**props, "geometry": seg_line_geo})

        segments_gdf = (
            gpd.GeoDataFrame(segment_records, geometry="geometry", crs=self.geographic_crs)
            if segment_records
            else gpd.GeoDataFrame(
                columns=[
                    "segment_id",
                    "osm_id",
                    "road_name",
                    "highway",
                    "length_meters",
                    "start_node",
                    "end_node",
                    "oneway",
                    "geometry",
                ],
                geometry="geometry",
                crs=self.geographic_crs,
            )
        )

        # Compute connectivity & topology metrics
        undirected = graph.to_undirected()
        wcc_list = list(nx.weakly_connected_components(graph)) if graph.number_of_nodes() > 0 else []
        scc_count = nx.number_strongly_connected_components(graph) if graph.number_of_nodes() > 0 else 0
        largest_wcc_nodes = max((len(c) for c in wcc_list), default=0)
        largest_wcc_pct = (
            round((largest_wcc_nodes / graph.number_of_nodes()) * 100.0, 2)
            if graph.number_of_nodes() > 0
            else 0.0
        )

        genuine_intersections = sum(1 for _, deg in undirected.degree() if deg >= 3)
        dead_ends = sum(1 for _, deg in undirected.degree() if deg == 1)
        oneway_seg_count = sum(1 for s in segment_records if s["oneway"] in {"yes", "-1"})
        bidir_seg_count = len(segment_records) - oneway_seg_count
        total_len_km = round(sum(s["length_meters"] for s in segment_records) / 1000.0, 3)

        limitations = self._build_topology_limitations(
            wcc_count=len(wcc_list),
            largest_wcc_pct=largest_wcc_pct,
            dead_ends=dead_ends,
            unconnected_2d_crossings=unconnected_2d_crossings,
            multi_layer_nodes=len(multi_layer_nodes),
        )

        generated_at = datetime.now(timezone.utc).isoformat()
        report: dict[str, Any] = {
            "input_geojson": input_source,
            "geographic_crs": self.geographic_crs,
            "metric_crs": self.metric_crs,
            "generated_at": generated_at,
            "summary": {
                "original_feature_count": original_count,
                "generated_segment_count": len(segment_records),
                "total_segment_length_km": total_len_km,
                "graph_node_count": graph.number_of_nodes(),
                "graph_edge_count": graph.number_of_edges(),
                "weakly_connected_components": len(wcc_list),
                "strongly_connected_components": scc_count,
                "invalid_geometry_count": invalid_geometry_count,
                "zero_length_count": zero_length_count,
                "duplicate_geometry_count": duplicate_geometry_count,
            },
            "topology": {
                "genuine_intersection_nodes": genuine_intersections,
                "dead_end_nodes": dead_ends,
                "oneway_segment_count": oneway_seg_count,
                "bidirectional_segment_count": bidir_seg_count,
                "grade_separated_nodes_avoided": len(multi_layer_nodes),
                "unconnected_2d_crossings": unconnected_2d_crossings,
                "largest_wcc_nodes": largest_wcc_nodes,
                "largest_wcc_share_pct": largest_wcc_pct,
                "isolated_component_count": max(0, len(wcc_list) - 1),
            },
            "topology_limitations": limitations,
        }

        segments_path = output_dir / "sitabuldi_road_segments.geojson"
        graphml_path = output_dir / "sitabuldi_road_graph.graphml"
        report_json_path = reports_dir / "phase2_network_report.json"
        report_md_path = reports_dir / "phase2_network_report.md"

        geojson_payload = {
            "type": "FeatureCollection",
            "name": "sitabuldi_road_segments",
            "metadata": {
                "input_geojson": input_source,
                "geographic_crs": self.geographic_crs,
                "metric_crs": self.metric_crs,
                "generated_at": generated_at,
                "segment_count": len(segment_features),
            },
            "features": segment_features,
        }
        segments_path.write_text(
            json.dumps(geojson_payload, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )
        nx.write_graphml(graph, graphml_path)
        report_json_path.write_text(
            json.dumps(report, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )
        report_md_path.write_text(_format_markdown_report(report), encoding="utf-8")

        return NetworkBuildResult(
            segments_geojson_path=segments_path,
            graphml_path=graphml_path,
            report_json_path=report_json_path,
            report_md_path=report_md_path,
            graph=graph,
            segments_gdf=segments_gdf,
            report=report,
        )

    @staticmethod
    def _count_unconnected_crossings(valid_ways: list[dict[str, Any]]) -> int:
        if len(valid_ways) < 2:
            return 0
        geoms = [w["geom_metric"] for w in valid_ways]
        node_sets = [set(w["node_ids"]) for w in valid_ways]
        tree = STRtree(geoms)
        crossings = 0
        for i, geom_i in enumerate(geoms):
            for j in tree.query(geom_i):
                if j <= i:
                    continue
                if not node_sets[i].intersection(node_sets[j]) and geom_i.crosses(geoms[j]):
                    crossings += 1
        return crossings

    @staticmethod
    def _build_topology_limitations(
        wcc_count: int,
        largest_wcc_pct: float,
        dead_ends: int,
        unconnected_2d_crossings: int,
        multi_layer_nodes: int,
    ) -> list[str]:
        limitations: list[str] = []
        if wcc_count > 1:
            limitations.append(
                f"Candidate-only subgraph has {wcc_count} weakly connected components "
                f"(largest holds {largest_wcc_pct}% of nodes) because excluded collector/arterial "
                "roads (primary/secondary/tertiary) and unreviewed service roads bridge local pockets."
            )
        if dead_ends > 0:
            limitations.append(
                f"{dead_ends} dead-end nodes exist; some are genuine cul-de-sacs while others "
                "terminate at excluded main roads or at the Sitabuldi bounding-box boundary."
            )
        if unconnected_2d_crossings > 0:
            limitations.append(
                f"Detected {unconnected_2d_crossings} 2D line crossings without shared OSM nodes; "
                "preserved as non-intersecting per OSM topology."
            )
        if multi_layer_nodes > 0:
            limitations.append(
                f"Avoided {multi_layer_nodes} false intersections where OSM node IDs spanned "
                "different vertical layers (bridge/tunnel/layer tags)."
            )
        if not limitations:
            limitations.append("No major topology anomalies detected in the candidate road network.")
        return limitations
