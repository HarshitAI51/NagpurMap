"""Phase 5: Transparent roadside parking suitability assessment."""

from __future__ import annotations

import json
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import geopandas as gpd
import networkx as nx
from shapely.geometry import mapping

from parkease.config import PROCESSED_DATA_DIR, REPORTS_DIR
from parkease.suitability.verification_store import (
    SuitabilityStatus,
    VerificationRecord,
    VerificationStore,
)

MAP_STATE_COLORS: dict[str, str] = {
    "green": "#16a34a",   # Legally verified available parking area (capacity > 0)
    "yellow": "#eab308",  # Candidate awaiting field inspection
    "red": "#dc2626",     # Restricted or Rejected
    "grey": "#64748b",    # Insufficient information / Needs more information
}

RESTRICTIVE_ACCESS_VALUES = frozenset({"no", "private", "emergency", "military", "delivery"})
RESTRICTIVE_PARKING_VALUES = frozenset({"no", "no_parking", "no_stopping", "fire_lane"})


@dataclass
class SuitabilityResult:
    """Outputs and summary metrics from Phase 5 suitability assessment."""

    suitability_geojson_path: Path
    report_json_path: Path
    report_md_path: Path
    report: dict[str, Any]


def _parse_numeric_width(raw_width: Any) -> float | None:
    if raw_width is None:
        return None
    text = str(raw_width).strip().lower().replace("m", "").strip()
    try:
        val = float(text)
        return val if val > 0 else None
    except ValueError:
        return None


def _parse_lanes(raw_lanes: Any) -> int | None:
    if raw_lanes is None:
        return None
    try:
        val = int(float(str(raw_lanes).strip()))
        return val if val > 0 else None
    except ValueError:
        return None


def compute_map_color_state(
    status: SuitabilityStatus,
    verification: VerificationRecord | None = None,
) -> tuple[str, str]:
    """Map suitability status + verified capacity to (state_name, hex_color)."""
    if status == "Legally verified":
        if (
            verification is not None
            and verification.legal_parking_permission
            and (verification.verified_capacity or 0) > 0
        ):
            return "green", MAP_STATE_COLORS["green"]
        return "grey", MAP_STATE_COLORS["grey"]
    if status == "Candidate for field inspection":
        return "yellow", MAP_STATE_COLORS["yellow"]
    if status in {"Restricted", "Rejected"}:
        return "red", MAP_STATE_COLORS["red"]
    return "grey", MAP_STATE_COLORS["grey"]


def assess_single_segment(
    props: dict[str, Any],
    start_degree: int,
    end_degree: int,
    verification: VerificationRecord | None = None,
) -> dict[str, Any]:
    """Score and classify a single road segment transparently without inventing data."""
    osm_tags: dict[str, Any] = props.get("osm_tags") if isinstance(props.get("osm_tags"), dict) else {}
    highway = str(props.get("highway") or osm_tags.get("highway") or "unknown")
    length_m = float(props.get("length_meters") or 0.0)

    # 1. Road type score (0-25)
    road_type_scores = {"residential": 25.0, "living_street": 20.0, "unclassified": 18.0}
    road_type_score = road_type_scores.get(highway, 10.0)

    # 2. Usable length & intersection clearance (0-25)
    # Deduct 10m setback at junctions (degree >= 3), 5m at dead-ends/termini
    start_setback = 10.0 if start_degree >= 3 else 5.0
    end_setback = 10.0 if end_degree >= 3 else 5.0
    usable_curb_m = round(max(0.0, length_m - (start_setback + end_setback)), 2)

    if usable_curb_m >= 40.0:
        length_score = 25.0
    elif usable_curb_m >= 20.0:
        length_score = 18.0
    elif usable_curb_m >= 10.0:
        length_score = 10.0
    else:
        length_score = 2.0

    # 3. Connectivity score (0-20)
    is_assigned = props.get("assignment_status") == "assigned" or bool(props.get("cluster_id"))
    if is_assigned and (start_degree >= 2 or end_degree >= 2):
        connectivity_score = 20.0
    elif is_assigned:
        connectivity_score = 14.0
    else:
        connectivity_score = 8.0

    # 4. Width / lanes availability (0-15) — NEVER invent missing widths
    missing_data_fields: list[str] = []
    width_m = _parse_numeric_width(props.get("width") or osm_tags.get("width"))
    lanes = _parse_lanes(osm_tags.get("lanes"))

    if width_m is not None:
        if width_m >= 5.5:
            width_score = 15.0
        elif width_m >= 4.0:
            width_score = 10.0
        else:
            width_score = 0.0
    elif lanes is not None:
        width_score = 10.0 if lanes >= 2 else 4.0
        missing_data_fields.append("width")
    else:
        width_score = 0.0
        missing_data_fields.extend(["width", "lanes"])

    # 5. Pedestrian, parking, access, emergency tags (0-15)
    access_val = str(props.get("access") or osm_tags.get("access") or "").strip().lower()
    if not access_val:
        missing_data_fields.append("access")

    sidewalk_val = osm_tags.get("sidewalk") or osm_tags.get("footway")
    if not sidewalk_val:
        missing_data_fields.append("sidewalk_or_footpath")

    parking_tags = {
        k: str(v).strip().lower()
        for k, v in osm_tags.items()
        if k.startswith("parking")
    }
    if not parking_tags:
        missing_data_fields.append("osm_parking_tags")

    if not osm_tags.get("surface") and not props.get("surface"):
        missing_data_fields.append("surface")

    # Building entrances and emergency access are not present in standard way tags
    if "entrance" not in osm_tags:
        missing_data_fields.append("building_entrances")
    if "emergency" not in osm_tags:
        missing_data_fields.append("emergency_access")

    has_restriction = (
        access_val in RESTRICTIVE_ACCESS_VALUES
        or any(v in RESTRICTIVE_PARKING_VALUES for v in parking_tags.values())
    )

    if has_restriction:
        tag_score = 0.0
    else:
        tag_score = 8.0
        if sidewalk_val:
            tag_score += 4.0
        if parking_tags:
            tag_score += 3.0

    total_score = round(
        road_type_score + length_score + connectivity_score + width_score + tag_score, 2
    )

    # Automated preliminary classification (OSM alone NEVER grants 'Legally verified')
    if has_restriction:
        auto_status: SuitabilityStatus = "Restricted"
        rationale = "OSM access or parking restriction tag prohibits general roadside parking."
    elif usable_curb_m < 8.0 or (width_m is not None and width_m < 3.5):
        auto_status = "Rejected"
        rationale = (
            "Insufficient usable curb length between intersections or road width < 3.5 m "
            "for safe emergency passage."
        )
    elif usable_curb_m >= 15.0 and total_score >= 45.0:
        auto_status = "Candidate for field inspection"
        rationale = (
            "Local road geometry and intersection clearance warrant field inspection; "
            "legal permission and width remain unverified."
        )
    else:
        auto_status = "Needs more information"
        rationale = (
            "Insufficient OSM width/access data or short usable length; "
            "requires additional survey data."
        )

    final_status: SuitabilityStatus = (
        verification.suitability_status if verification is not None else auto_status
    )
    map_state, map_color = compute_map_color_state(final_status, verification)

    return {
        "suitability_score": total_score,
        "score_breakdown": {
            "road_type_score": road_type_score,
            "usable_length_score": length_score,
            "connectivity_score": connectivity_score,
            "width_availability_score": width_score,
            "access_and_pedestrian_score": tag_score,
        },
        "estimated_usable_curb_length_meters": usable_curb_m,
        "start_node_degree": start_degree,
        "end_node_degree": end_degree,
        "measured_width_meters": width_m,
        "osm_lanes": lanes,
        "missing_data_fields": missing_data_fields,
        "auto_suitability_status": auto_status,
        "suitability_status": final_status,
        "suitability_rationale": rationale,
        "map_color_state": map_state,
        "map_color": map_color,
        "legal_parking_permission": (
            verification.legal_parking_permission if verification else False
        ),
        "vehicle_types_permitted": (
            verification.vehicle_types_permitted if verification else []
        ),
        "verified_capacity": verification.verified_capacity if verification else None,
        "restrictions": verification.restrictions if verification else None,
        "verification_source": verification.verification_source if verification else None,
        "verification_date": verification.verification_date if verification else None,
        "verification_notes": verification.notes if verification else None,
        "verification_evidence": verification.evidence if verification else None,
    }


def _format_markdown_report(report: dict[str, Any]) -> str:
    s = report["summary"]
    lines = [
        "# ParkEase Phase 5 Roadside Parking Suitability Report",
        "",
        "> **Important**: OpenStreetMap data alone cannot establish whether roadside parking is legally permitted. "
        "Segments marked `Candidate for field inspection` or `Needs more information` require physical verification.",
        "",
        "## Summary Metrics",
        f"- **Total Segments Assessed**: {s['total_segments']}",
        f"- **Total Clusters Covered**: {s['total_clusters']}",
        f"- **Mean Suitability Score**: {s['mean_suitability_score']} / 100",
        f"- **Legally Verified Segments**: {s['status_counts'].get('Legally verified', 0)}",
        f"- **Candidate for Field Inspection**: {s['status_counts'].get('Candidate for field inspection', 0)}",
        f"- **Needs More Information**: {s['status_counts'].get('Needs more information', 0)}",
        f"- **Restricted**: {s['status_counts'].get('Restricted', 0)}",
        f"- **Rejected**: {s['status_counts'].get('Rejected', 0)}",
        "",
        "## Map Visual States",
        "| Color State | Segment Count | Meaning |",
        "| --- | ---: | --- |",
        f"| Green (`#16a34a`) | {s['map_state_counts'].get('green', 0)} | Legally verified available parking (verified capacity > 0) |",
        f"| Yellow (`#eab308`) | {s['map_state_counts'].get('yellow', 0)} | Candidate awaiting field inspection |",
        f"| Red (`#dc2626`) | {s['map_state_counts'].get('red', 0)} | Restricted or Rejected |",
        f"| Grey (`#64748b`) | {s['map_state_counts'].get('grey', 0)} | Insufficient information / Needs more information |",
        "",
        "## Missing Data Documentation (Why OSM Alone Is Insufficient)",
        "| Missing Attribute | Segments Missing | Share (%) |",
        "| --- | ---: | ---: |",
    ]
    for field, cnt in sorted(report["missing_data_summary"].items(), key=lambda kv: -kv[1]):
        pct = round((cnt / max(1, s["total_segments"])) * 100.0, 1)
        lines.append(f"| `{field}` | {cnt} | {pct}% |")

    return "\n".join(lines) + "\n"


class SuitabilityAssessor:
    """Evaluates Phase 2/3 road segments and integrates administrator verifications."""

    def __init__(self, verification_store: VerificationStore | None = None) -> None:
        self.verification_store = verification_store or VerificationStore()

    def assess_from_files(
        self,
        road_segments_path: Path = PROCESSED_DATA_DIR / "sitabuldi_road_segments.geojson",
        cluster_segments_path: Path = PROCESSED_DATA_DIR / "sitabuldi_cluster_segments.geojson",
        graphml_path: Path = PROCESSED_DATA_DIR / "sitabuldi_road_graph.graphml",
        output_dir: Path = PROCESSED_DATA_DIR,
        reports_dir: Path = REPORTS_DIR,
    ) -> SuitabilityResult:
        """Assess all Sitabuldi segments and export suitability GeoJSON + reports."""
        road_fc = json.loads(Path(road_segments_path).read_text(encoding="utf-8"))
        cluster_fc = json.loads(Path(cluster_segments_path).read_text(encoding="utf-8"))
        graph = nx.read_graphml(graphml_path)
        undirected = graph.to_undirected()

        cluster_lookup = {
            f["properties"]["segment_id"]: f["properties"]
            for f in cluster_fc.get("features", [])
        }
        verifications = self.verification_store.load_all()

        assessed_features: list[dict[str, Any]] = []
        status_counts: Counter[str] = Counter()
        map_state_counts: Counter[str] = Counter()
        missing_counts: Counter[str] = Counter()
        scores: list[float] = []
        cluster_ids: set[str] = set()

        for feat in road_fc.get("features", []):
            props = dict(feat.get("properties") or {})
            sid = str(props["segment_id"])
            cinfo = cluster_lookup.get(sid, {})
            props["cluster_id"] = cinfo.get("cluster_id")
            props["cluster_name"] = cinfo.get("cluster_name")
            props["assignment_status"] = cinfo.get("assignment_status", "unassigned")
            if props["cluster_id"]:
                cluster_ids.add(str(props["cluster_id"]))

            u = str(props.get("start_node", ""))
            v = str(props.get("end_node", ""))
            deg_u = int(undirected.degree(u)) if u in undirected else 1
            deg_v = int(undirected.degree(v)) if v in undirected else 1

            assessment = assess_single_segment(
                props=props,
                start_degree=deg_u,
                end_degree=deg_v,
                verification=verifications.get(sid),
            )
            merged_props = {**props, **assessment}
            assessed_features.append(
                {
                    "type": "Feature",
                    "geometry": feat["geometry"],
                    "properties": merged_props,
                }
            )

            status_counts[assessment["suitability_status"]] += 1
            map_state_counts[assessment["map_color_state"]] += 1
            scores.append(assessment["suitability_score"])
            for mf in assessment["missing_data_fields"]:
                missing_counts[mf] += 1

        generated_at = datetime.now(timezone.utc).isoformat()
        output_dir = Path(output_dir)
        reports_dir = Path(reports_dir)
        output_dir.mkdir(parents=True, exist_ok=True)
        reports_dir.mkdir(parents=True, exist_ok=True)

        suitability_path = output_dir / "sitabuldi_suitability.geojson"
        report_json_path = reports_dir / "phase5_suitability_report.json"
        report_md_path = reports_dir / "phase5_suitability_report.md"

        suitability_path.write_text(
            json.dumps(
                {
                    "type": "FeatureCollection",
                    "name": "sitabuldi_suitability",
                    "metadata": {
                        "generated_at": generated_at,
                        "segment_count": len(assessed_features),
                        "note": "OSM data alone does not establish legal parking.",
                    },
                    "features": assessed_features,
                },
                indent=2,
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )

        report: dict[str, Any] = {
            "generated_at": generated_at,
            "summary": {
                "total_segments": len(assessed_features),
                "total_clusters": len(cluster_ids),
                "mean_suitability_score": round(sum(scores) / max(1, len(scores)), 2),
                "status_counts": dict(status_counts),
                "map_state_counts": dict(map_state_counts),
            },
            "missing_data_summary": dict(missing_counts),
        }

        report_json_path.write_text(
            json.dumps(report, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )
        report_md_path.write_text(_format_markdown_report(report), encoding="utf-8")

        return SuitabilityResult(
            suitability_geojson_path=suitability_path,
            report_json_path=report_json_path,
            report_md_path=report_md_path,
            report=report,
        )
