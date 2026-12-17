"""Data loader, geometry validator, and color assignment for Phase 4 map APIs."""

from __future__ import annotations

import colorsys
import hashlib
import json
from pathlib import Path
from typing import Any

from shapely.geometry import shape

from parkease.config import PROCESSED_DATA_DIR, SITABULDI_PILOT

UNASSIGNED_COLOR = "#64748b"
VERIFICATION_DISCLAIMER = "UNVERIFIED PARKING CANDIDATES"


def cluster_color_from_id(cluster_id: str) -> str:
    """Generate a stable, high-contrast hex color from a cluster_id."""
    digest = hashlib.sha1(cluster_id.encode("utf-8")).hexdigest()
    idx = int(digest[:8], 16)
    # Golden-angle hue stepping for maximum visual separation
    hue = ((idx * 137.508) % 360.0) / 360.0
    saturation = 0.72
    lightness = 0.46
    r, g, b = colorsys.hls_to_rgb(hue, lightness, saturation)
    return f"#{int(r * 255):02x}{int(g * 255):02x}{int(b * 255):02x}"


class MapDataService:
    """Loads, validates, and serves Phase 3 cluster and segment GeoJSONs."""

    def __init__(
        self,
        clusters_path: Path = PROCESSED_DATA_DIR / "sitabuldi_parking_clusters.geojson",
        segments_path: Path = PROCESSED_DATA_DIR / "sitabuldi_cluster_segments.geojson",
    ) -> None:
        self.clusters_path = Path(clusters_path)
        self.segments_path = Path(segments_path)
        self._clusters_fc: dict[str, Any] | None = None
        self._segments_fc: dict[str, Any] | None = None
        self._summary: dict[str, Any] | None = None

    def _load(self) -> None:
        if self._clusters_fc is not None and self._segments_fc is not None:
            return

        if not self.clusters_path.exists():
            raise FileNotFoundError(f"Clusters GeoJSON not found: {self.clusters_path}")
        if not self.segments_path.exists():
            raise FileNotFoundError(f"Segments GeoJSON not found: {self.segments_path}")

        raw_clusters = json.loads(self.clusters_path.read_text(encoding="utf-8"))
        raw_segments = json.loads(self.segments_path.read_text(encoding="utf-8"))

        cluster_colors: dict[str, str] = {}
        valid_clusters: list[dict[str, Any]] = []
        invalid_cluster_geoms = 0

        min_x, min_y = float("inf"), float("inf")
        max_x, max_y = float("-inf"), float("-inf")

        for feat in raw_clusters.get("features", []):
            geom_dict = feat.get("geometry")
            props = dict(feat.get("properties") or {})
            try:
                geom = shape(geom_dict)
                if geom.is_empty or not geom.is_valid:
                    invalid_cluster_geoms += 1
                    continue
            except Exception:
                invalid_cluster_geoms += 1
                continue

            cid = str(props.get("cluster_id", ""))
            color = cluster_color_from_id(cid)
            cluster_colors[cid] = color
            props["color"] = color
            props["verification_label"] = VERIFICATION_DISCLAIMER
            # Guarantee no fabricated capacity/occupancy fields leak in
            for forbidden in ("estimated_capacity", "verified_capacity", "occupied_count", "available_count"):
                props.pop(forbidden, None)

            bx0, by0, bx1, by1 = geom.bounds
            min_x, min_y = min(min_x, bx0), min(min_y, by0)
            max_x, max_y = max(max_x, bx1), max(max_y, by1)

            valid_clusters.append(
                {
                    "type": "Feature",
                    "geometry": geom_dict,
                    "properties": props,
                }
            )

        valid_segments: list[dict[str, Any]] = []
        invalid_segment_geoms = 0
        assigned_count = 0
        unassigned_count = 0

        for feat in raw_segments.get("features", []):
            geom_dict = feat.get("geometry")
            props = dict(feat.get("properties") or {})
            try:
                geom = shape(geom_dict)
                if geom.is_empty or not geom.is_valid:
                    invalid_segment_geoms += 1
                    continue
            except Exception:
                invalid_segment_geoms += 1
                continue

            cid = props.get("cluster_id")
            if cid and str(cid) in cluster_colors:
                props["color"] = cluster_colors[str(cid)]
                assigned_count += 1
            else:
                props["color"] = UNASSIGNED_COLOR
                unassigned_count += 1

            props["verification_label"] = VERIFICATION_DISCLAIMER
            valid_segments.append(
                {
                    "type": "Feature",
                    "geometry": geom_dict,
                    "properties": props,
                }
            )

        if min_x == float("inf") and SITABULDI_PILOT.bbox is not None:
            b = SITABULDI_PILOT.bbox
            min_x, min_y, max_x, max_y = b.west, b.south, b.east, b.north

        center = [round((min_x + max_x) / 2.0, 6), round((min_y + max_y) / 2.0, 6)]

        self._clusters_fc = {
            "type": "FeatureCollection",
            "name": "sitabuldi_parking_clusters",
            "features": valid_clusters,
        }
        self._segments_fc = {
            "type": "FeatureCollection",
            "name": "sitabuldi_cluster_segments",
            "features": valid_segments,
        }
        self._summary = {
            "locality": SITABULDI_PILOT.display_name,
            "verification_status": VERIFICATION_DISCLAIMER,
            "total_clusters": len(valid_clusters),
            "total_segments": len(valid_segments),
            "assigned_segments": assigned_count,
            "unassigned_segments": unassigned_count,
            "invalid_cluster_geometries": invalid_cluster_geoms,
            "invalid_segment_geometries": invalid_segment_geoms,
            "center": center,
            "bounds": [round(min_x, 6), round(min_y, 6), round(max_x, 6), round(max_y, 6)],
        }

    def get_clusters(self) -> dict[str, Any]:
        self._load()
        assert self._clusters_fc is not None
        return self._clusters_fc

    def get_segments(self) -> dict[str, Any]:
        self._load()
        assert self._segments_fc is not None
        return self._segments_fc

    def get_summary(self) -> dict[str, Any]:
        self._load()
        assert self._summary is not None
        return self._summary
