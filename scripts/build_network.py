"""CLI entrypoint for Phase 2: Build road network graph and split segments."""

from __future__ import annotations

import argparse
from pathlib import Path

from parkease.config import PROCESSED_DATA_DIR, REPORTS_DIR
from parkease.network import RoadNetworkBuilder


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="ParkEase Phase 2: Construct road network graph from Phase 1 GeoJSON."
    )
    parser.add_argument(
        "--input",
        type=Path,
        default=PROCESSED_DATA_DIR / "sitabuldi_nagpur_roads.geojson",
        help="Path to Phase 1 candidate roads GeoJSON.",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=PROCESSED_DATA_DIR,
        help="Directory for segment GeoJSON and GraphML outputs.",
    )
    parser.add_argument(
        "--reports-dir",
        type=Path,
        default=REPORTS_DIR,
        help="Directory for Phase 2 JSON and Markdown reports.",
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    builder = RoadNetworkBuilder()
    result = builder.build_from_geojson(
        input_geojson_path=args.input,
        output_dir=args.output_dir,
        reports_dir=args.reports_dir,
    )
    s = result.report["summary"]
    print("Phase 2 Road Network Construction complete:")
    print(f"  Original features     : {s['original_feature_count']}")
    print(f"  Generated segments    : {s['generated_segment_count']} ({s['total_segment_length_km']} km)")
    print(f"  Graph nodes / edges   : {s['graph_node_count']} / {s['graph_edge_count']}")
    print(f"  Weakly connected comp : {s['weakly_connected_components']}")
    print(f"  Segments GeoJSON      : {result.segments_geojson_path}")
    print(f"  GraphML               : {result.graphml_path}")
    print(f"  Report (MD)           : {result.report_md_path}")


if __name__ == "__main__":
    main()
