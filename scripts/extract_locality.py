"""CLI entrypoint to extract OSM road datasets for a locality or bounding box."""

from __future__ import annotations

import argparse
import logging
import re

from parkease.config import BoundingBox, LocalityConfig, SITABULDI_PILOT
from parkease.extraction import RoadExtractor


def _slugify(value: str) -> str:
    return re.sub(r"[^a-zA-Z0-9]+", "_", value.strip().lower()).strip("_") or "locality"


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="ParkEase Phase 1: Extract clean local road datasets from Overpass API."
    )
    parser.add_argument(
        "--locality",
        type=str,
        default=None,
        help="Locality name to geocode via Nominatim (defaults to Sitabuldi pilot).",
    )
    parser.add_argument(
        "--bbox",
        nargs=4,
        type=float,
        metavar=("SOUTH", "WEST", "NORTH", "EAST"),
        default=None,
        help="Explicit WGS84 bounding box (south west north east).",
    )
    parser.add_argument(
        "--name",
        type=str,
        default=None,
        help="Optional slug/name prefix for output files.",
    )
    parser.add_argument(
        "--force-refresh",
        action="store_true",
        help="Ignore local raw cache and re-query Overpass API.",
    )
    return parser.parse_args()


def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )
    args = parse_args()

    if args.bbox is not None:
        bbox = BoundingBox(
            south=args.bbox[0],
            west=args.bbox[1],
            north=args.bbox[2],
            east=args.bbox[3],
        )
        display_name = args.name or "Custom Bounding Box"
        slug = _slugify(display_name)
        locality = LocalityConfig(slug=slug, display_name=display_name, bbox=bbox)
    elif args.locality is not None:
        slug = _slugify(args.name or args.locality)
        locality = LocalityConfig(
            slug=slug,
            display_name=args.locality,
            osm_query_name=args.locality,
        )
    else:
        locality = SITABULDI_PILOT

    extractor = RoadExtractor()
    result = extractor.extract_locality(locality, force_refresh=args.force_refresh)
    counts = result.report["counts"]
    print(f"Extraction complete for: {result.locality_name}")
    print(f"  Candidate roads : {counts['candidate_features']} -> {result.candidate_geojson_path}")
    print(f"  Service roads   : {counts['service_review_features']} -> {result.service_geojson_path}")
    print(f"  Excluded ways   : {counts['excluded_ways']}")
    print(f"  Report (MD)     : {result.report_md_path}")


if __name__ == "__main__":
    main()
