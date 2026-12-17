"""CLI entrypoint for Phase 3: Automatic Geographical Parking Cluster Generation."""

from __future__ import annotations

import argparse
from pathlib import Path

from parkease.clustering import ClusteringConfig, ParkingClusterGenerator
from parkease.config import PROCESSED_DATA_DIR, RAW_DATA_DIR, REPORTS_DIR, SITABULDI_PILOT


def _default_raw_overpass() -> Path | None:
    matches = sorted(RAW_DATA_DIR.glob("sitabuldi_nagpur_*.json"))
    return matches[0] if matches else None


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="ParkEase Phase 3: Generate geographical parking clusters from road segments."
    )
    parser.add_argument(
        "--segments",
        type=Path,
        default=PROCESSED_DATA_DIR / "sitabuldi_road_segments.geojson",
        help="Path to Phase 2 road segments GeoJSON.",
    )
    parser.add_argument(
        "--graph",
        type=Path,
        default=PROCESSED_DATA_DIR / "sitabuldi_road_graph.graphml",
        help="Path to Phase 2 candidate road GraphML.",
    )
    parser.add_argument(
        "--raw-overpass",
        type=Path,
        default=_default_raw_overpass(),
        help="Optional raw Overpass JSON for full vehicular road connectivity.",
    )
    parser.add_argument(
        "--max-radius",
        type=float,
        default=220.0,
        help="Max cluster radius in meters (default: 220).",
    )
    parser.add_argument(
        "--max-segments",
        type=int,
        default=18,
        help="Max segments per cluster (default: 18).",
    )
    parser.add_argument(
        "--max-connector",
        type=float,
        default=120.0,
        help="Max connector bridge distance in meters (default: 120).",
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    cfg = ClusteringConfig(
        max_cluster_radius_meters=args.max_radius,
        max_segments_per_cluster=args.max_segments,
        max_connector_distance_meters=args.max_connector,
    )
    generator = ParkingClusterGenerator(config=cfg)
    result = generator.generate_from_files(
        segments_geojson_path=args.segments,
        candidate_graphml_path=args.graph,
        raw_overpass_path=args.raw_overpass,
        bbox=SITABULDI_PILOT.bbox,
        output_dir=PROCESSED_DATA_DIR,
        reports_dir=REPORTS_DIR,
    )
    s = result.report["summary"]
    print("Phase 3 Geographical Clustering complete:")
    print(f"  Total clusters        : {s['total_clusters']}")
    print(f"  Assigned / Unassigned : {s['assigned_segments']} / {s['unassigned_segments']}")
    print(f"  Largest / Smallest    : {s['largest_cluster_segments']} / {s['smallest_cluster_segments']} segments")
    print(f"  Clusters GeoJSON      : {result.clusters_geojson_path}")
    print(f"  Cluster Segments      : {result.cluster_segments_geojson_path}")
    print(f"  Report (MD)           : {result.report_md_path}")


if __name__ == "__main__":
    main()
