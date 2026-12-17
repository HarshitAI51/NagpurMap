"""Phase 3: Automatic network-constrained geographical parking cluster generation."""

from __future__ import annotations

import hashlib
import heapq
import json
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import geopandas as gpd
import networkx as nx
from pydantic import BaseModel, Field
from pyproj import Geod, Transformer
from shapely.geometry import LineString, Point, Polygon, mapping
from shapely.ops import transform, unary_union

from parkease.config import (
    BoundingBox,
    CANDIDATE_HIGHWAY_TYPES,
    GEOGRAPHIC_CRS,
    METRIC_CRS,
    PROCESSED_DATA_DIR,
    REPORTS_DIR,
    REVIEW_HIGHWAY_TYPES,
    SITABULDI_PILOT,
)

WGS84_GEOD = Geod(ellps="WGS84")

VEHICULAR_HIGHWAY_TYPES: frozenset[str] = (
    CANDIDATE_HIGHWAY_TYPES
    | REVIEW_HIGHWAY_TYPES
    | frozenset(
        {
            "motorway",
            "motorway_link",
            "trunk",
            "trunk_link",
            "primary",
            "primary_link",
            "secondary",
            "secondary_link",
            "tertiary",
            "tertiary_link",
        }
    )
)


class ClusteringConfig(BaseModel):
    """Configurable parameters for network-based geographical clustering."""

    locality_slug: str = "sitabuldi"
    max_cluster_radius_meters: float = Field(default=220.0, gt=0.0)
    max_segments_per_cluster: int = Field(default=18, ge=1)
    min_segments_per_cluster: int = Field(default=2, ge=1)
    max_connector_distance_meters: float = Field(default=120.0, ge=0.0)
    max_cluster_road_length_meters: float = Field(default=1800.0, gt=0.0)
    cluster_buffer_meters: float = Field(default=20.0, gt=0.0)
    boundary_tolerance_meters: float = Field(default=30.0, ge=0.0)


@dataclass
class ClusteringResult:
    """Outputs and summary metrics from Phase 3 clustering."""

    clusters_geojson_path: Path
    cluster_segments_geojson_path: Path
    report_json_path: Path
    report_md_path: Path
    clusters_gdf: gpd.GeoDataFrame
    segments_gdf: gpd.GeoDataFrame
    report: dict[str, Any]


def _make_cluster_id(locality_slug: str, segment_ids: list[str]) -> str:
    digest = hashlib.sha1("|".join(sorted(segment_ids)).encode("utf-8")).hexdigest()[:8]
    return f"clu_{locality_slug}_{digest}"


def _auto_cluster_name(road_names: list[str | None], cluster_id: str) -> str:
    valid_names = [n.strip() for n in road_names if isinstance(n, str) and n.strip()]
    if valid_names:
        top_name = Counter(valid_names).most_common(1)[0][0]
        return f"{top_name} Cluster"
    short_code = cluster_id.rsplit("_", 1)[-1].upper()
    return f"Local Lane Cluster {short_code}"


def build_full_vehicular_graph(
    raw_overpass_path: Path,
    metric_crs: str = METRIC_CRS,
    geographic_crs: str = GEOGRAPHIC_CRS,
) -> nx.Graph:
    """Build an undirected full vehicular road graph from raw Overpass JSON for connectivity."""
    raw = json.loads(Path(raw_overpass_path).read_text(encoding="utf-8"))
    transformer = Transformer.from_crs(geographic_crs, metric_crs, always_xy=True)

    nodes_geo: dict[int, tuple[float, float]] = {}
    nodes_metric: dict[int, tuple[float, float]] = {}
    for elem in raw.get("elements", []):
        if elem.get("type") == "node" and "lat" in elem and "lon" in elem:
            nid = int(elem["id"])
            lon, lat = float(elem["lon"]), float(elem["lat"])
            nodes_geo[nid] = (lon, lat)
            nodes_metric[nid] = transformer.transform(lon, lat)

    full_graph = nx.Graph()
    for elem in raw.get("elements", []):
        if elem.get("type") != "way":
            continue
        tags = elem.get("tags", {})
        highway = tags.get("highway")
        if highway not in VEHICULAR_HIGHWAY_TYPES:
            continue

        way_nodes = [int(n) for n in elem.get("nodes", []) if int(n) in nodes_metric]
        if len(way_nodes) < 2:
            continue

        is_candidate = highway in CANDIDATE_HIGHWAY_TYPES
        for a, b in zip(way_nodes[:-1], way_nodes[1:]):
            ax, ay = nodes_metric[a]
            bx, by = nodes_metric[b]
            dist_m = float(((ax - bx) ** 2 + (ay - by) ** 2) ** 0.5)
            if str(a) not in full_graph:
                full_graph.add_node(str(a), x=nodes_geo[a][0], y=nodes_geo[a][1], x_m=ax, y_m=ay)
            if str(b) not in full_graph:
                full_graph.add_node(str(b), x=nodes_geo[b][0], y=nodes_geo[b][1], x_m=bx, y_m=by)
            full_graph.add_edge(
                str(a),
                str(b),
                length_meters=dist_m,
                highway=highway,
                is_candidate=is_candidate,
            )

    return full_graph


def _format_markdown_report(report: dict[str, Any]) -> str:
    summary = report["summary"]
    conn = report["connectivity_analysis"]
    params = report["algorithm"]["parameters"]
    lines = [
        "# ParkEase Phase 3 Geographical Parking Clustering Report",
        "",
        "## Summary Metrics",
        f"- **Total Clusters Generated**: {summary['total_clusters']}",
        f"- **Total Candidate Segments**: {summary['total_segments']}",
        f"- **Assigned Segments**: {summary['assigned_segments']}",
        f"- **Unassigned Segments**: {summary['unassigned_segments']}",
        f"- **Largest Cluster (segments / length)**: {summary['largest_cluster_segments']} segments "
        f"({summary['largest_cluster_length_m']} m)",
        f"- **Smallest Cluster (segments / length)**: {summary['smallest_cluster_segments']} segments "
        f"({summary['smallest_cluster_length_m']} m)",
        f"- **Mean Segments per Cluster**: {summary['mean_segments_per_cluster']}",
        "",
        "## Connectivity Analysis (Phase 2 -> Phase 3)",
        f"- **Phase 2 Candidate-Only Weakly Connected Components**: {conn['candidate_only_wcc']}",
        f"- **Full-Network Components Touching Candidate Nodes**: {conn['full_network_candidate_components']}",
        f"- **Components Bridged via Excluded Major/Service Roads**: {conn['components_bridged_by_connectors']}",
        f"- **Candidate Dead-End Nodes**: {conn['candidate_dead_end_nodes']}",
        f"- **Connected to Major/Service Road**: {conn['dead_ends_connected_to_major_road']}",
        f"- **Terminating at Extraction Boundary**: {conn['dead_ends_at_boundary']}",
        f"- **Genuine Dead-Ends (Cul-de-Sacs)**: {conn['genuine_dead_ends']}",
        "",
        "## Algorithm & Parameters",
        f"- **Algorithm**: `{report['algorithm']['name']}`",
        f"- **Max Cluster Radius (m)**: {params['max_cluster_radius_meters']}",
        f"- **Max Segments per Cluster**: {params['max_segments_per_cluster']}",
        f"- **Min Segments per Cluster**: {params['min_segments_per_cluster']}",
        f"- **Max Connector Bridge Distance (m)**: {params['max_connector_distance_meters']}",
        f"- **Max Cluster Road Length (m)**: {params['max_cluster_road_length_meters']}",
        "",
        "## Cluster Breakdown",
        "| Cluster ID | Cluster Name | Segments | Total Length (m) | Connectivity Score | Status |",
        "| --- | --- | ---: | ---: | ---: | --- |",
    ]
    for clu in report["clusters"]:
        lines.append(
            f"| `{clu['cluster_id']}` | {clu['cluster_name']} | {clu['segment_count']} | "
            f"{clu['total_road_length_meters']} | {clu['connectivity_score']} | `{clu['cluster_status']}` |"
        )

    lines.extend(["", "## Known Limitations"])
    for lim in report["limitations"]:
        lines.append(f"- {lim}")

    return "\n".join(lines) + "\n"


class ParkingClusterGenerator:
    """Generates network-constrained geographical parking clusters from road segments."""

    def __init__(
        self,
        config: ClusteringConfig | None = None,
        geographic_crs: str = GEOGRAPHIC_CRS,
        metric_crs: str = METRIC_CRS,
    ) -> None:
        self.config = config or ClusteringConfig()
        self.geographic_crs = geographic_crs
        self.metric_crs = metric_crs
        self._to_metric = Transformer.from_crs(geographic_crs, metric_crs, always_xy=True)
        self._to_geo = Transformer.from_crs(metric_crs, geographic_crs, always_xy=True)

    def generate_from_files(
        self,
        segments_geojson_path: Path,
        candidate_graphml_path: Path,
        raw_overpass_path: Path | None = None,
        bbox: BoundingBox | None = SITABULDI_PILOT.bbox,
        neighbourhood_boundaries: list[Polygon] | None = None,
        output_dir: Path = PROCESSED_DATA_DIR,
        reports_dir: Path = REPORTS_DIR,
    ) -> ClusteringResult:
        """Load Phase 2 outputs (and optional raw Overpass connectors) and generate clusters."""
        segments_gdf = gpd.read_file(segments_geojson_path)
        if segments_gdf.crs is None:
            segments_gdf = segments_gdf.set_crs(self.geographic_crs)
        elif str(segments_gdf.crs) != self.geographic_crs:
            segments_gdf = segments_gdf.to_crs(self.geographic_crs)

        candidate_graph = nx.read_graphml(candidate_graphml_path)
        full_graph = (
            build_full_vehicular_graph(raw_overpass_path, self.metric_crs, self.geographic_crs)
            if raw_overpass_path and Path(raw_overpass_path).exists()
            else candidate_graph.to_undirected()
        )

        return self.generate(
            segments_gdf=segments_gdf,
            candidate_graph=candidate_graph,
            full_graph=full_graph,
            bbox=bbox,
            neighbourhood_boundaries=neighbourhood_boundaries,
            output_dir=output_dir,
            reports_dir=reports_dir,
        )

    def generate(
        self,
        segments_gdf: gpd.GeoDataFrame,
        candidate_graph: nx.Graph,
        full_graph: nx.Graph | None = None,
        bbox: BoundingBox | None = None,
        neighbourhood_boundaries: list[Polygon] | None = None,
        output_dir: Path = PROCESSED_DATA_DIR,
        reports_dir: Path = REPORTS_DIR,
    ) -> ClusteringResult:
        """Run connectivity analysis and network-constrained clustering."""
        output_dir = Path(output_dir)
        reports_dir = Path(reports_dir)
        output_dir.mkdir(parents=True, exist_ok=True)
        reports_dir.mkdir(parents=True, exist_ok=True)

        if segments_gdf.crs is None:
            segments_gdf = segments_gdf.set_crs(self.geographic_crs)
        elif str(segments_gdf.crs) != self.geographic_crs:
            segments_gdf = segments_gdf.to_crs(self.geographic_crs)

        full_undirected = (full_graph or candidate_graph).to_undirected()
        cand_undirected = candidate_graph.to_undirected()

        # Filter valid LineString candidate segments
        segs_metric = segments_gdf.to_crs(self.metric_crs)
        valid_indices: list[int] = []
        invalid_dropped = 0
        for i in range(len(segments_gdf)):
            g_geo = segments_gdf.iloc[i].geometry
            g_met = segs_metric.iloc[i].geometry
            if (
                g_geo is None
                or g_met is None
                or g_geo.is_empty
                or g_met.is_empty
                or not g_geo.is_valid
                or g_geo.geom_type != "LineString"
                or g_met.length <= 1e-6
            ):
                invalid_dropped += 1
                continue
            valid_indices.append(i)

        seg_meta: dict[str, dict[str, Any]] = {}
        ordered_seg_ids: list[str] = []
        node_to_segs: dict[str, list[str]] = defaultdict(list)

        boundaries_metric = (
            [transform(self._to_metric.transform, p) for p in neighbourhood_boundaries]
            if neighbourhood_boundaries
            else None
        )

        for i in valid_indices:
            row_geo = segments_gdf.iloc[i]
            row_met = segs_metric.iloc[i]
            sid = str(row_geo["segment_id"])
            u = str(row_geo["start_node"])
            v = str(row_geo["end_node"])
            geom_m: LineString = row_met.geometry
            centroid: Point = geom_m.centroid
            length_m = float(row_geo.get("length_meters") or geom_m.length)

            boundary_idx = -1
            if boundaries_metric:
                for b_idx, b_poly in enumerate(boundaries_metric):
                    if b_poly.intersects(centroid):
                        boundary_idx = b_idx
                        break

            seg_meta[sid] = {
                "segment_id": sid,
                "osm_id": int(row_geo["osm_id"]),
                "road_name": row_geo.get("road_name") if isinstance(row_geo.get("road_name"), str) else None,
                "highway": str(row_geo.get("highway") or "unknown"),
                "start_node": u,
                "end_node": v,
                "length_meters": round(length_m, 2),
                "geom_geo": row_geo.geometry,
                "geom_metric": geom_m,
                "centroid_m": centroid,
                "boundary_idx": boundary_idx,
            }
            ordered_seg_ids.append(sid)
            node_to_segs[u].append(sid)
            node_to_segs[v].append(sid)

        # Connectivity analysis (Phase 2 vs Full Network)
        conn_analysis = self._analyze_connectivity(
            cand_undirected=cand_undirected,
            full_undirected=full_undirected,
            bbox=bbox,
        )

        # Build segment adjacency graph (direct shared node + bounded connector bridge)
        seg_adj = self._build_segment_adjacency(
            ordered_seg_ids=ordered_seg_ids,
            seg_meta=seg_meta,
            node_to_segs=node_to_segs,
            full_undirected=full_undirected,
        )

        # Deterministic spatial-then-ID sort for seed selection
        ordered_seg_ids.sort(
            key=lambda sid: (
                -seg_adj.degree(sid),
                round(seg_meta[sid]["centroid_m"].y, 0),
                round(seg_meta[sid]["centroid_m"].x, 0),
                sid,
            )
        )

        # Network-constrained region growing
        assigned_cluster: dict[str, str] = {}
        cluster_records: list[dict[str, Any]] = []
        cluster_features: list[dict[str, Any]] = []
        generated_at = datetime.now(timezone.utc).isoformat()

        for seed_id in ordered_seg_ids:
            if seed_id in assigned_cluster:
                continue
            if seg_adj.degree(seed_id) == 0 and self.config.min_segments_per_cluster > 1:
                continue

            selected = self._grow_cluster_from_seed(
                seed_id=seed_id,
                seg_adj=seg_adj,
                seg_meta=seg_meta,
                assigned_cluster=assigned_cluster,
            )

            if len(selected) < self.config.min_segments_per_cluster:
                continue

            cluster_id = _make_cluster_id(self.config.locality_slug, selected)
            for sid in selected:
                assigned_cluster[sid] = cluster_id

            cluster_rec, cluster_feat = self._build_cluster_record(
                cluster_id=cluster_id,
                segment_ids=selected,
                seg_meta=seg_meta,
                seg_adj=seg_adj,
                generated_at=generated_at,
            )
            cluster_records.append(cluster_rec)
            cluster_features.append(cluster_feat)

        # Build cluster_segments GeoJSON & GeoDataFrame
        seg_features: list[dict[str, Any]] = []
        seg_rows: list[dict[str, Any]] = []
        cluster_name_map = {c["cluster_id"]: c["cluster_name"] for c in cluster_records}

        for i in valid_indices:
            row = segments_gdf.iloc[i]
            sid = str(row["segment_id"])
            cid = assigned_cluster.get(sid)
            props = {
                "segment_id": sid,
                "osm_id": int(row["osm_id"]),
                "road_name": seg_meta[sid]["road_name"],
                "highway": seg_meta[sid]["highway"],
                "length_meters": seg_meta[sid]["length_meters"],
                "start_node": seg_meta[sid]["start_node"],
                "end_node": seg_meta[sid]["end_node"],
                "cluster_id": cid,
                "cluster_name": cluster_name_map.get(cid) if cid else None,
                "assignment_status": "assigned" if cid else "unassigned",
                "verification_status": "unverified",
            }
            seg_features.append(
                {
                    "type": "Feature",
                    "geometry": mapping(row.geometry),
                    "properties": props,
                }
            )
            seg_rows.append({**props, "geometry": row.geometry})

        clusters_gdf = (
            gpd.GeoDataFrame(cluster_records, geometry="geometry", crs=self.geographic_crs)
            if cluster_records
            else gpd.GeoDataFrame(
                columns=[
                    "cluster_id",
                    "cluster_name",
                    "geometry",
                    "segment_ids",
                    "segment_count",
                    "total_road_length_meters",
                    "candidate_segment_count",
                    "unverified_segment_count",
                    "verified_segment_count",
                    "connectivity_score",
                    "cluster_status",
                ],
                geometry="geometry",
                crs=self.geographic_crs,
            )
        )
        out_segments_gdf = gpd.GeoDataFrame(seg_rows, geometry="geometry", crs=self.geographic_crs)

        seg_counts = [c["segment_count"] for c in cluster_records]
        len_counts = [c["total_road_length_meters"] for c in cluster_records]
        unassigned_count = len(valid_indices) - len(assigned_cluster)

        report_clusters = [
            {k: v for k, v in rec.items() if k != "geometry"} for rec in cluster_records
        ]

        report: dict[str, Any] = {
            "generated_at": generated_at,
            "summary": {
                "total_clusters": len(cluster_records),
                "total_segments": len(valid_indices),
                "invalid_segments_dropped": invalid_dropped,
                "assigned_segments": len(assigned_cluster),
                "unassigned_segments": unassigned_count,
                "largest_cluster_segments": max(seg_counts, default=0),
                "smallest_cluster_segments": min(seg_counts, default=0),
                "largest_cluster_length_m": round(max(len_counts, default=0.0), 2),
                "smallest_cluster_length_m": round(min(len_counts, default=0.0), 2),
                "mean_segments_per_cluster": (
                    round(sum(seg_counts) / len(seg_counts), 2) if seg_counts else 0.0
                ),
            },
            "connectivity_analysis": conn_analysis,
            "algorithm": {
                "name": "network_constrained_region_growing",
                "description": (
                    "Deterministic region-growing over a segment adjacency graph combining direct "
                    "shared-node connections and bounded full-network connector bridges, subject to "
                    "metric radius, segment count, road length, and optional neighbourhood boundaries."
                ),
                "parameters": self.config.model_dump(),
            },
            "clusters": report_clusters,
            "limitations": self._build_limitations(unassigned_count, conn_analysis),
        }

        clusters_path = output_dir / "sitabuldi_parking_clusters.geojson"
        cluster_segs_path = output_dir / "sitabuldi_cluster_segments.geojson"
        report_json_path = reports_dir / "phase3_clustering_report.json"
        report_md_path = reports_dir / "phase3_clustering_report.md"

        clusters_path.write_text(
            json.dumps(
                {
                    "type": "FeatureCollection",
                    "name": "sitabuldi_parking_clusters",
                    "metadata": {"generated_at": generated_at, "cluster_count": len(cluster_features)},
                    "features": cluster_features,
                },
                indent=2,
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        cluster_segs_path.write_text(
            json.dumps(
                {
                    "type": "FeatureCollection",
                    "name": "sitabuldi_cluster_segments",
                    "metadata": {"generated_at": generated_at, "segment_count": len(seg_features)},
                    "features": seg_features,
                },
                indent=2,
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        report_json_path.write_text(
            json.dumps(report, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )
        report_md_path.write_text(_format_markdown_report(report), encoding="utf-8")

        return ClusteringResult(
            clusters_geojson_path=clusters_path,
            cluster_segments_geojson_path=cluster_segs_path,
            report_json_path=report_json_path,
            report_md_path=report_md_path,
            clusters_gdf=clusters_gdf,
            segments_gdf=out_segments_gdf,
            report=report,
        )

    def _analyze_connectivity(
        self,
        cand_undirected: nx.Graph,
        full_undirected: nx.Graph,
        bbox: BoundingBox | None,
    ) -> dict[str, Any]:
        cand_nodes = set(cand_undirected.nodes())
        cand_wcc = nx.number_connected_components(cand_undirected) if cand_nodes else 0

        full_comps_touching_cand = sum(
            1 for comp in nx.connected_components(full_undirected) if comp & cand_nodes
        )

        bbox_metric_poly: Polygon | None = None
        if bbox is not None:
            sw = self._to_metric.transform(bbox.west, bbox.south)
            ne = self._to_metric.transform(bbox.east, bbox.north)
            bbox_metric_poly = Polygon(
                [(sw[0], sw[1]), (ne[0], sw[1]), (ne[0], ne[1]), (sw[0], ne[1])]
            )

        dead_end_nodes = [n for n, d in cand_undirected.degree() if d == 1]
        major_connected = 0
        boundary_terminating = 0
        genuine_dead_ends = 0

        for n in dead_end_nodes:
            full_deg = full_undirected.degree(n) if n in full_undirected else 1
            if full_deg > 1:
                major_connected += 1
                continue

            if bbox_metric_poly is not None:
                ndata = cand_undirected.nodes[n]
                if "x_metric" in ndata and "y_metric" in ndata:
                    pt = Point(float(ndata["x_metric"]), float(ndata["y_metric"]))
                else:
                    xm, ym = self._to_metric.transform(float(ndata["x"]), float(ndata["y"]))
                    pt = Point(xm, ym)
                if bbox_metric_poly.boundary.distance(pt) <= self.config.boundary_tolerance_meters:
                    boundary_terminating += 1
                    continue

            genuine_dead_ends += 1

        return {
            "candidate_only_wcc": cand_wcc,
            "full_network_candidate_components": full_comps_touching_cand,
            "components_bridged_by_connectors": max(0, cand_wcc - full_comps_touching_cand),
            "candidate_dead_end_nodes": len(dead_end_nodes),
            "dead_ends_connected_to_major_road": major_connected,
            "dead_ends_at_boundary": boundary_terminating,
            "genuine_dead_ends": genuine_dead_ends,
        }

    def _build_segment_adjacency(
        self,
        ordered_seg_ids: list[str],
        seg_meta: dict[str, dict[str, Any]],
        node_to_segs: dict[str, list[str]],
        full_undirected: nx.Graph,
    ) -> nx.Graph:
        adj = nx.Graph()
        for sid in ordered_seg_ids:
            adj.add_node(sid)

        # 1. Direct shared-node adjacency
        for sids in node_to_segs.values():
            for i in range(len(sids)):
                for j in range(i + 1, len(sids)):
                    s1, s2 = sids[i], sids[j]
                    if seg_meta[s1]["boundary_idx"] != seg_meta[s2]["boundary_idx"]:
                        continue
                    adj.add_edge(s1, s2, link_type="direct", connector_distance=0.0)

        # 2. Bounded full-network connector bridges (via non-candidate roads)
        max_conn = self.config.max_connector_distance_meters
        if max_conn <= 0 or full_undirected.number_of_edges() == 0:
            return adj

        # Only run Dijkstra from endpoints of candidate segments that exist in full_undirected
        endpoint_to_segs: dict[str, list[str]] = defaultdict(list)
        for sid in ordered_seg_ids:
            u = seg_meta[sid]["start_node"]
            v = seg_meta[sid]["end_node"]
            if u in full_undirected:
                endpoint_to_segs[u].append(sid)
            if v in full_undirected:
                endpoint_to_segs[v].append(sid)

        for src_node, src_sids in endpoint_to_segs.items():
            lengths = nx.single_source_dijkstra_path_length(
                full_undirected,
                src_node,
                cutoff=max_conn,
                weight="length_meters",
            )
            for dst_node, dist_m in lengths.items():
                if dst_node == src_node or dst_node not in endpoint_to_segs:
                    continue
                for s1 in src_sids:
                    for s2 in endpoint_to_segs[dst_node]:
                        if s1 == s2 or adj.has_edge(s1, s2):
                            continue
                        if seg_meta[s1]["boundary_idx"] != seg_meta[s2]["boundary_idx"]:
                            continue
                        adj.add_edge(
                            s1,
                            s2,
                            link_type="connector_bridge",
                            connector_distance=round(float(dist_m), 2),
                        )

        return adj

    def _grow_cluster_from_seed(
        self,
        seed_id: str,
        seg_adj: nx.Graph,
        seg_meta: dict[str, dict[str, Any]],
        assigned_cluster: dict[str, str],
    ) -> list[str]:
        seed_centroid = seg_meta[seed_id]["centroid_m"]
        selected: list[str] = [seed_id]
        selected_set: set[str] = {seed_id}
        total_len = seg_meta[seed_id]["length_meters"]

        # Priority queue: (connector_distance, euclidean_dist_to_seed, segment_id)
        pq: list[tuple[float, float, str]] = []
        for nbr in seg_adj.neighbors(seed_id):
            if nbr in assigned_cluster or nbr in selected_set:
                continue
            edge_data = seg_adj.get_edge_data(seed_id, nbr) or {}
            c_dist = float(edge_data.get("connector_distance", 0.0))
            e_dist = float(seed_centroid.distance(seg_meta[nbr]["centroid_m"]))
            heapq.heappush(pq, (c_dist, e_dist, nbr))

        while pq and len(selected) < self.config.max_segments_per_cluster:
            c_dist, e_dist, cand_id = heapq.heappop(pq)
            if cand_id in assigned_cluster or cand_id in selected_set:
                continue

            cand_len = seg_meta[cand_id]["length_meters"]
            if total_len + cand_len > self.config.max_cluster_road_length_meters:
                continue
            if e_dist > self.config.max_cluster_radius_meters:
                continue

            selected.append(cand_id)
            selected_set.add(cand_id)
            total_len += cand_len

            for nbr in seg_adj.neighbors(cand_id):
                if nbr in assigned_cluster or nbr in selected_set:
                    continue
                edge_data = seg_adj.get_edge_data(cand_id, nbr) or {}
                nbr_c_dist = c_dist + float(edge_data.get("connector_distance", 0.0))
                nbr_e_dist = float(seed_centroid.distance(seg_meta[nbr]["centroid_m"]))
                if nbr_e_dist <= self.config.max_cluster_radius_meters:
                    heapq.heappush(pq, (nbr_c_dist, nbr_e_dist, nbr))

        return selected

    def _build_cluster_record(
        self,
        cluster_id: str,
        segment_ids: list[str],
        seg_meta: dict[str, dict[str, Any]],
        seg_adj: nx.Graph,
        generated_at: str,
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        sorted_ids = sorted(segment_ids)
        road_names = [seg_meta[sid]["road_name"] for sid in sorted_ids]
        cluster_name = _auto_cluster_name(road_names, cluster_id)
        total_length = round(sum(seg_meta[sid]["length_meters"] for sid in sorted_ids), 2)

        # Build geographical cluster polygon in metric CRS, then project to WGS84
        buffered = [
            seg_meta[sid]["geom_metric"].buffer(self.config.cluster_buffer_meters)
            for sid in sorted_ids
        ]
        hull_metric = unary_union(buffered).convex_hull
        hull_geo = transform(self._to_geo.transform, hull_metric)

        # Connectivity score: 0..1 based on internal edge density within the cluster
        sub = seg_adj.subgraph(sorted_ids)
        n = len(sorted_ids)
        direct_edges = sum(
            1 for _, _, d in sub.edges(data=True) if d.get("link_type") == "direct"
        )
        total_edges = sub.number_of_edges()
        # A connected tree of n segments has n-1 edges; extra edges indicate grid redundancy
        if n <= 1:
            conn_score = 0.0
        else:
            raw_ratio = (0.7 * total_edges + 0.3 * direct_edges) / max(1, n)
            conn_score = round(min(1.0, raw_ratio), 3)

        record = {
            "cluster_id": cluster_id,
            "cluster_name": cluster_name,
            "geometry": hull_geo,
            "segment_ids": sorted_ids,
            "segment_count": n,
            "total_road_length_meters": total_length,
            "candidate_segment_count": n,
            "unverified_segment_count": n,
            "verified_segment_count": 0,
            "connectivity_score": conn_score,
            "cluster_status": "unverified_candidate_cluster",
            "generated_at": generated_at,
        }
        feature = {
            "type": "Feature",
            "geometry": mapping(hull_geo),
            "properties": {k: v for k, v in record.items() if k != "geometry"},
        }
        return record, feature

    @staticmethod
    def _build_limitations(unassigned_count: int, conn: dict[str, Any]) -> list[str]:
        lims = [
            "Clusters represent geographical discovery units of unverified candidate lanes, "
            "not legally permitted parking zones or real-time capacity.",
        ]
        if unassigned_count > 0:
            lims.append(
                f"{unassigned_count} candidate segments remain unassigned because they are isolated "
                "beyond the configured connector bridge distance or below min_segments_per_cluster."
            )
        if conn["dead_ends_at_boundary"] > 0:
            lims.append(
                f"{conn['dead_ends_at_boundary']} road endpoints terminate at the Sitabuldi bounding-box "
                "boundary; connectivity outside the pilot bbox is not included."
            )
        return lims
