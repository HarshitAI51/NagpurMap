"""Isolated Demo Mode environment for ParkEase hackathon presentation.

All demo clusters, segments, verifications, sessions, observations, and historical
priors are stored in a dedicated demo directory (default: data/demo/) and NEVER
touch real Sitabuldi operational records or PostgreSQL tables.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from parkease.config import DATA_DIR
from parkease.intelligence import HistoricalDemandModel, ProbabilisticOccupancyEstimator
from parkease.occupancy import OccupancyCoordinator
from parkease.suitability.assessor import assess_single_segment
from parkease.suitability.verification_store import VerificationRecord, VerificationStore

DEMO_DATA_DIR = DATA_DIR / "demo"
DEMO_BANNER_TEXT = "DEMO MODE — SIMULATED PARKING DATA"

DEMO_CLUSTERS_FC: dict[str, Any] = {
    "type": "FeatureCollection",
    "name": "sitabuldi_demo_clusters",
    "features": [
        {
            "type": "Feature",
            "geometry": {
                "type": "Polygon",
                "coordinates": [
                    [
                        [79.0815, 21.1415],
                        [79.0858, 21.1415],
                        [79.0858, 21.1445],
                        [79.0815, 21.1445],
                        [79.0815, 21.1415],
                    ]
                ],
            },
            "properties": {
                "cluster_id": "demo_clu_central",
                "cluster_name": "Demo Central Sitabuldi Pocket",
                "segment_ids": ["demo_seg_a", "demo_seg_b", "demo_seg_c"],
                "segment_count": 3,
                "total_road_length_meters": 210.0,
                "connectivity_score": 0.92,
                "cluster_status": "demo_simulated_cluster",
                "color": "#245B4A",
                "verification_label": DEMO_BANNER_TEXT,
            },
        }
    ],
}

DEMO_BASE_SEGMENTS: list[dict[str, Any]] = [
    {
        "type": "Feature",
        "geometry": {
            "type": "LineString",
            "coordinates": [[79.0820, 21.1426], [79.0832, 21.1426]],
        },
        "properties": {
            "segment_id": "demo_seg_a",
            "osm_id": 990001,
            "road_name": "Demo Road A — Abhyankar Side Lane",
            "highway": "residential",
            "length_meters": 75.0,
            "start_node": "demo_n1",
            "end_node": "demo_n2",
            "start_node_degree": 3,
            "end_node_degree": 2,
            "cluster_id": "demo_clu_central",
            "cluster_name": "Demo Central Sitabuldi Pocket",
            "assignment_status": "assigned",
            "osm_tags": {"highway": "residential", "surface": "asphalt"},
            "is_demo": True,
        },
    },
    {
        "type": "Feature",
        "geometry": {
            "type": "LineString",
            "coordinates": [[79.0832, 21.1426], [79.0844, 21.1429]],
        },
        "properties": {
            "segment_id": "demo_seg_b",
            "osm_id": 990002,
            "road_name": "Demo Road B — Modi Lane Cross",
            "highway": "living_street",
            "length_meters": 70.0,
            "start_node": "demo_n2",
            "end_node": "demo_n3",
            "start_node_degree": 2,
            "end_node_degree": 3,
            "cluster_id": "demo_clu_central",
            "cluster_name": "Demo Central Sitabuldi Pocket",
            "assignment_status": "assigned",
            "osm_tags": {"highway": "living_street"},
            "is_demo": True,
        },
    },
    {
        "type": "Feature",
        "geometry": {
            "type": "LineString",
            "coordinates": [[79.0844, 21.1429], [79.0853, 21.1436]],
        },
        "properties": {
            "segment_id": "demo_seg_c",
            "osm_id": 990003,
            "road_name": "Demo Road C — Tekdi Market Spur",
            "highway": "residential",
            "length_meters": 65.0,
            "start_node": "demo_n3",
            "end_node": "demo_n4",
            "start_node_degree": 3,
            "end_node_degree": 1,
            "cluster_id": "demo_clu_central",
            "cluster_name": "Demo Central Sitabuldi Pocket",
            "assignment_status": "assigned",
            "osm_tags": {"highway": "residential"},
            "is_demo": True,
        },
    },
]


class DemoEnvironment:
    """Self-contained, resettable Demo Mode environment using real ParkEase business logic."""

    def __init__(self, demo_dir: Path = DEMO_DATA_DIR) -> None:
        self.demo_dir = Path(demo_dir)
        self.verifications_path = self.demo_dir / "demo_verifications.json"
        self.occupancy_path = self.demo_dir / "demo_occupancy_state.json"
        self.history_path = self.demo_dir / "demo_historical_demand.json"

        self.verification_store = VerificationStore(store_path=self.verifications_path)
        self.coordinator = OccupancyCoordinator(
            verification_store=self.verification_store,
            state_path=self.occupancy_path,
        )
        self.historical_model = HistoricalDemandModel(history_path=self.history_path)
        self.estimator = ProbabilisticOccupancyEstimator(
            coordinator=self.coordinator,
            historical_model=self.historical_model,
        )
        self._ensure_seeded()

    def _ensure_seeded(self) -> None:
        if not self.verifications_path.exists():
            self.reset()

    def reset(self) -> dict[str, Any]:
        """Reset all demo verifications, sessions, observations, and history to baseline."""
        self.demo_dir.mkdir(parents=True, exist_ok=True)
        for path in (self.verifications_path, self.occupancy_path, self.history_path):
            if path.exists():
                path.unlink()

        self.verification_store = VerificationStore(store_path=self.verifications_path)
        self.verification_store.upsert(
            VerificationRecord(
                segment_id="demo_seg_a",
                suitability_status="Legally verified",
                legal_parking_permission=True,
                vehicle_types_permitted=["car", "two_wheeler"],
                verified_capacity=4,
                restrictions="DEMO: 2-hour curb limit",
                verification_source="DEMO Field Survey",
                verification_date="2026-12-19",
                notes="DEMO simulated verified curb bays",
                evidence="DEMO-EVIDENCE-A",
            )
        )
        self.verification_store.upsert(
            VerificationRecord(
                segment_id="demo_seg_b",
                suitability_status="Legally verified",
                legal_parking_permission=True,
                vehicle_types_permitted=["two_wheeler", "car"],
                verified_capacity=3,
                restrictions="DEMO: Parallel parking only",
                verification_source="DEMO Field Survey",
                verification_date="2026-12-19",
                notes="DEMO simulated verified side lane",
                evidence="DEMO-EVIDENCE-B",
            )
        )
        # demo_seg_c intentionally left unverified ('Candidate for field inspection')

        self.coordinator = OccupancyCoordinator(
            verification_store=self.verification_store,
            state_path=self.occupancy_path,
        )
        self.historical_model = HistoricalDemandModel(history_path=self.history_path)
        self.estimator = ProbabilisticOccupancyEstimator(
            coordinator=self.coordinator,
            historical_model=self.historical_model,
        )

        # Seed 1 active session on Demo Road B so drivers see realistic occupied/available contrast
        self.coordinator.start_session(
            segment_id="demo_seg_b",
            user_id="demo_seed_driver_1",
            vehicle_type="car",
            confirmation_source="driver_app",
        )
        return self.get_driver_feed()

    def get_merged_segments(self) -> dict[str, Any]:
        verifications = self.verification_store.load_all()
        features: list[dict[str, Any]] = []
        for base in DEMO_BASE_SEGMENTS:
            props = dict(base["properties"])
            sid = props["segment_id"]
            assessment = assess_single_segment(
                props=props,
                start_degree=int(props["start_node_degree"]),
                end_degree=int(props["end_node_degree"]),
                verification=verifications.get(sid),
            )
            merged = {**props, **assessment, "is_demo": True, "demo_label": "DEMO"}
            features.append(
                {
                    "type": "Feature",
                    "geometry": base["geometry"],
                    "properties": merged,
                }
            )
        return {
            "type": "FeatureCollection",
            "name": "sitabuldi_demo_segments",
            "features": features,
        }

    def get_driver_feed(self) -> dict[str, Any]:
        suit_fc = self.get_merged_segments()
        verifications = self.verification_store.load_all()
        eligible_count = 0

        for feat in suit_fc["features"]:
            props = feat["properties"]
            sid = str(props["segment_id"])
            ver = verifications.get(sid)
            is_verified = (
                ver is not None
                and ver.suitability_status == "Legally verified"
                and ver.legal_parking_permission
                and (ver.verified_capacity or 0) > 0
            )
            if is_verified:
                eligible_count += 1
                avail = self.coordinator.get_segment_availability(sid)
                est = self.estimator.estimate_segment(sid)
                props["live_availability"] = avail.model_dump(mode="json")
                props["live_intelligence"] = est.model_dump(mode="json", exclude={"evidence_records"})
            else:
                props["live_availability"] = None
                props["live_intelligence"] = None

        return {
            "demo_mode": True,
            "demo_banner": DEMO_BANNER_TEXT,
            "summary": {
                "locality": "Sitabuldi, Nagpur (DEMO)",
                "total_clusters": len(DEMO_CLUSTERS_FC["features"]),
                "total_segments": len(suit_fc["features"]),
                "assigned_segments": len(suit_fc["features"]),
                "unassigned_segments": 0,
            },
            "clusters": DEMO_CLUSTERS_FC,
            "segments": suit_fc,
            "eligible_segments": eligible_count,
            "estimates_available": eligible_count > 0,
        }
