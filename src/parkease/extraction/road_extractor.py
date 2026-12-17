"""Road dataset extraction, filtering, GeoJSON export, and summary reporting."""

from __future__ import annotations

import json
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from pyproj import Geod
from shapely.geometry import LineString, mapping

from parkease.config import (
    BoundingBox,
    CANDIDATE_HIGHWAY_TYPES,
    EXCLUDED_HIGHWAY_TYPES,
    LocalityConfig,
    PROCESSED_DATA_DIR,
    REVIEW_HIGHWAY_TYPES,
)
from parkease.extraction.overpass_client import OverpassClient

WGS84_GEOD = Geod(ellps="WGS84")

RELEVANT_TAG_KEYS = (
    "highway",
    "name",
    "name:en",
    "alt_name",
    "oneway",
    "lanes",
    "width",
    "surface",
    "maxspeed",
    "access",
    "service",
    "bridge",
    "tunnel",
    "layer",
    "sidewalk",
    "footway",
    "lit",
    "parking:lane:left",
    "parking:lane:right",
    "parking:lane:both",
    "parking:left",
    "parking:right",
    "parking:both",
)


@dataclass
class ExtractionResult:
    """Outputs and metadata from a locality road extraction run."""

    locality_slug: str
    locality_name: str
    bbox: BoundingBox
    candidate_geojson_path: Path
    service_geojson_path: Path
    report_json_path: Path
    report_md_path: Path
    report: dict[str, Any]


def classify_highway(highway_value: str) -> str:
    """Classify an OSM highway tag into candidate, service_review, or excluded."""
    if highway_value in CANDIDATE_HIGHWAY_TYPES:
        return "candidate"
    if highway_value in REVIEW_HIGHWAY_TYPES:
        return "service_review"
    if highway_value in EXCLUDED_HIGHWAY_TYPES:
        return "excluded"
    return "excluded"


def extract_road_name(tags: dict[str, Any]) -> str | None:
    """Resolve the best available road name from OSM tags, or None if unnamed."""
    for key in ("name", "name:en", "alt_name", "official_name"):
        val = tags.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    return None


def _build_geojson_feature(
    way: dict[str, Any],
    coords: list[tuple[float, float]],
    bucket: str,
    extracted_at: str,
) -> dict[str, Any]:
    tags: dict[str, Any] = way.get("tags", {})
    highway_type = str(tags.get("highway", "unknown"))
    road_name = extract_road_name(tags)
    line = LineString(coords)
    length_m = round(float(WGS84_GEOD.geometry_length(line)), 2)
    node_ids = [int(nid) for nid in way.get("nodes", [])]

    preserved_tags = {k: tags[k] for k in RELEVANT_TAG_KEYS if k in tags}

    return {
        "type": "Feature",
        "geometry": mapping(line),
        "properties": {
            "osm_id": int(way["id"]),
            "osm_type": "way",
            "road_name": road_name,
            "has_name": road_name is not None,
            "road_type": highway_type,
            "extraction_bucket": bucket,
            "review_required": bucket == "service_review",
            "parking_status": (
                "needs_field_verification" if bucket == "service_review" else "candidate"
            ),
            "verification_status": "unverified",
            "length_meters": length_m,
            "node_count": len(node_ids),
            "start_node_id": node_ids[0] if node_ids else None,
            "end_node_id": node_ids[-1] if node_ids else None,
            "osm_node_ids": node_ids,
            "oneway": tags.get("oneway"),
            "bridge": tags.get("bridge"),
            "tunnel": tags.get("tunnel"),
            "layer": tags.get("layer"),
            "width": tags.get("width"),
            "surface": tags.get("surface"),
            "access": tags.get("access"),
            "osm_tags": preserved_tags,
            "source": "OpenStreetMap / Overpass API",
            "extracted_at": extracted_at,
        },
    }


def _write_feature_collection(
    path: Path,
    features: list[dict[str, Any]],
    metadata: dict[str, Any],
) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    collection = {
        "type": "FeatureCollection",
        "name": path.stem,
        "metadata": metadata,
        "features": features,
    }
    path.write_text(
        json.dumps(collection, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )


def _format_markdown_report(report: dict[str, Any]) -> str:
    meta = report["extraction_metadata"]
    counts = report["counts"]
    lines = [
        f"# ParkEase Phase 1 Extraction Report — {meta['locality_name']}",
        "",
        "## Extraction Metadata",
        f"- **Locality Slug**: `{meta['locality_slug']}`",
        f"- **Bounding Box (S, W, N, E)**: `{meta['bbox']['south']}, {meta['bbox']['west']}, {meta['bbox']['north']}, {meta['bbox']['east']}`",
        f"- **Extracted At (UTC)**: `{meta['extracted_at']}`",
        f"- **Source**: `{meta['source']}`",
        f"- **Cache Hit**: `{meta['cache_hit']}`",
        f"- **Raw Cache File**: `{meta['raw_cache_path']}`",
        "",
        "## Feature Summary",
        f"- **Total Raw OSM Ways Inspected**: {counts['raw_ways_total']}",
        f"- **Candidate Parking Roads (GeoJSON)**: {counts['candidate_features']} "
        f"({report['lengths_km']['candidate_total_km']} km)",
        f"- **Service Roads (Separate Manual Review GeoJSON)**: {counts['service_review_features']} "
        f"({report['lengths_km']['service_review_total_km']} km)",
        f"- **Excluded Ways (Highways / Pedestrian / Other)**: {counts['excluded_ways']}",
        f"- **Dropped (Invalid/Insufficient Geometry)**: {counts['dropped_invalid_geometry']}",
        f"- **Named Candidate Roads**: {counts['candidate_named']} | "
        f"**Unnamed Candidate Roads**: {counts['candidate_unnamed']}",
        "",
        "## Candidate Road Types",
        "| Highway Type | Feature Count |",
        "| --- | ---: |",
    ]
    for rtype, cnt in sorted(report["candidate_by_type"].items()):
        lines.append(f"| `{rtype}` | {cnt} |")

    lines.extend(
        [
            "",
            "## Excluded Road Types (Not Included in Candidate Dataset)",
            "| Highway Type | Raw Way Count |",
            "| --- | ---: |",
        ]
    )
    for rtype, cnt in sorted(report["excluded_by_type"].items()):
        lines.append(f"| `{rtype}` | {cnt} |")

    return "\n".join(lines) + "\n"


class RoadExtractor:
    """Extracts, filters, and exports clean road GeoJSON datasets from Overpass."""

    def __init__(
        self,
        client: OverpassClient | None = None,
        output_dir: Path = PROCESSED_DATA_DIR,
    ) -> None:
        self.client = client or OverpassClient()
        self.output_dir = Path(output_dir)
        self.output_dir.mkdir(parents=True, exist_ok=True)

    def extract_locality(
        self,
        locality: LocalityConfig,
        force_refresh: bool = False,
    ) -> ExtractionResult:
        """Fetch and process road data for a LocalityConfig."""
        bbox = locality.bbox
        geocode_meta: dict[str, Any] = {}
        if bbox is None:
            if not locality.osm_query_name:
                raise ValueError("LocalityConfig must provide either bbox or osm_query_name")
            bbox, geocode_meta = self.client.resolve_locality_bbox(
                locality.osm_query_name,
                force_refresh=force_refresh,
            )

        raw_data, fetch_meta = self.client.fetch_roads(
            bbox=bbox,
            cache_name=locality.slug,
            force_refresh=force_refresh,
        )
        return self.process_raw_overpass(
            raw_data=raw_data,
            locality_slug=locality.slug,
            locality_name=locality.display_name,
            bbox=bbox,
            fetch_meta={**fetch_meta, "geocode": geocode_meta},
        )

    def process_raw_overpass(
        self,
        raw_data: dict[str, Any],
        locality_slug: str,
        locality_name: str,
        bbox: BoundingBox,
        fetch_meta: dict[str, Any] | None = None,
    ) -> ExtractionResult:
        """Transform raw Overpass JSON into clean GeoJSON datasets and a summary report."""
        fetch_meta = fetch_meta or {}
        extracted_at = datetime.now(timezone.utc).isoformat()

        elements = raw_data.get("elements", [])
        nodes_by_id: dict[int, tuple[float, float]] = {}
        ways: list[dict[str, Any]] = []

        for elem in elements:
            etype = elem.get("type")
            if etype == "node" and "lat" in elem and "lon" in elem:
                nodes_by_id[int(elem["id"])] = (float(elem["lon"]), float(elem["lat"]))
            elif etype == "way" and "highway" in elem.get("tags", {}):
                ways.append(elem)

        candidate_features: list[dict[str, Any]] = []
        service_features: list[dict[str, Any]] = []

        raw_highway_counts: Counter[str] = Counter()
        candidate_by_type: Counter[str] = Counter()
        excluded_by_type: Counter[str] = Counter()
        dropped_invalid = 0

        for way in ways:
            tags = way.get("tags", {})
            highway_type = str(tags.get("highway", "unknown"))
            raw_highway_counts[highway_type] += 1

            bucket = classify_highway(highway_type)
            if bucket == "excluded":
                excluded_by_type[highway_type] += 1
                continue

            coords = [
                nodes_by_id[int(nid)]
                for nid in way.get("nodes", [])
                if int(nid) in nodes_by_id
            ]
            if len(coords) < 2:
                dropped_invalid += 1
                continue

            feature = _build_geojson_feature(
                way=way,
                coords=coords,
                bucket=bucket,
                extracted_at=extracted_at,
            )
            if bucket == "candidate":
                candidate_features.append(feature)
                candidate_by_type[highway_type] += 1
            else:
                service_features.append(feature)

        candidate_named = sum(
            1 for f in candidate_features if f["properties"]["has_name"]
        )
        candidate_unnamed = len(candidate_features) - candidate_named
        candidate_len_m = sum(
            f["properties"]["length_meters"] for f in candidate_features
        )
        service_len_m = sum(f["properties"]["length_meters"] for f in service_features)

        extraction_metadata = {
            "locality_slug": locality_slug,
            "locality_name": locality_name,
            "bbox": bbox.model_dump(),
            "extracted_at": extracted_at,
            "source": "OpenStreetMap / Overpass API",
            "cache_hit": fetch_meta.get("cache_hit", False),
            "raw_cache_path": fetch_meta.get("cache_path"),
            "endpoint_used": fetch_meta.get("endpoint_used"),
            "query_hash": fetch_meta.get("query_hash"),
        }

        candidate_path = self.output_dir / f"{locality_slug}_roads.geojson"
        service_path = self.output_dir / f"{locality_slug}_service_roads.geojson"
        report_json_path = self.output_dir / f"{locality_slug}_extraction_report.json"
        report_md_path = self.output_dir / f"{locality_slug}_extraction_report.md"

        _write_feature_collection(candidate_path, candidate_features, extraction_metadata)
        _write_feature_collection(service_path, service_features, extraction_metadata)

        report: dict[str, Any] = {
            "extraction_metadata": extraction_metadata,
            "counts": {
                "raw_ways_total": len(ways),
                "candidate_features": len(candidate_features),
                "service_review_features": len(service_features),
                "excluded_ways": sum(excluded_by_type.values()),
                "dropped_invalid_geometry": dropped_invalid,
                "candidate_named": candidate_named,
                "candidate_unnamed": candidate_unnamed,
            },
            "lengths_km": {
                "candidate_total_km": round(candidate_len_m / 1000.0, 3),
                "service_review_total_km": round(service_len_m / 1000.0, 3),
            },
            "raw_highway_counts": dict(raw_highway_counts),
            "candidate_by_type": dict(candidate_by_type),
            "excluded_by_type": dict(excluded_by_type),
            "outputs": {
                "candidate_geojson": str(candidate_path),
                "service_review_geojson": str(service_path),
                "report_json": str(report_json_path),
                "report_md": str(report_md_path),
            },
        }

        report_json_path.write_text(
            json.dumps(report, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )
        report_md_path.write_text(
            _format_markdown_report(report),
            encoding="utf-8",
        )

        return ExtractionResult(
            locality_slug=locality_slug,
            locality_name=locality_name,
            bbox=bbox,
            candidate_geojson_path=candidate_path,
            service_geojson_path=service_path,
            report_json_path=report_json_path,
            report_md_path=report_md_path,
            report=report,
        )
