"""Idempotent CLI migration from ParkEase GeoJSON/JSON files into PostgreSQL + PostGIS."""

from __future__ import annotations

import argparse
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from sqlalchemy import text

from parkease.config import PROCESSED_DATA_DIR, get_database_url
from parkease.db import (
    DatabaseManager,
    PostgresHistoricalDemandRepository,
    PostgresSpatialRepository,
    PostgresVerificationRepository,
)
from parkease.intelligence.models import HistoricalPatternRecord
from parkease.suitability.verification_store import VerificationRecord


@dataclass
class EntityCounts:
    imported: int = 0
    updated: int = 0
    skipped: int = 0
    failed: int = 0

    def as_dict(self) -> dict[str, int]:
        return {
            "imported": self.imported,
            "updated": self.updated,
            "skipped": self.skipped,
            "failed": self.failed,
        }


@dataclass
class MigrationSummary:
    clusters: EntityCounts = field(default_factory=EntityCounts)
    segments: EntityCounts = field(default_factory=EntityCounts)
    verifications: EntityCounts = field(default_factory=EntityCounts)
    sessions: EntityCounts = field(default_factory=EntityCounts)
    observations: EntityCounts = field(default_factory=EntityCounts)
    audit_events: EntityCounts = field(default_factory=EntityCounts)
    historical_records: EntityCounts = field(default_factory=EntityCounts)

    def as_dict(self) -> dict[str, dict[str, int]]:
        return {
            "parking_clusters": self.clusters.as_dict(),
            "road_segments": self.segments.as_dict(),
            "segment_verifications": self.verifications.as_dict(),
            "parking_sessions": self.sessions.as_dict(),
            "occupancy_observations": self.observations.as_dict(),
            "audit_events": self.audit_events.as_dict(),
            "historical_demand_records": self.historical_records.as_dict(),
        }


def run_migration(
    db: DatabaseManager,
    data_dir: Path = PROCESSED_DATA_DIR,
) -> MigrationSummary:
    """Import GeoJSON/JSON datasets into PostgreSQL + PostGIS idempotently without modifying source files."""
    data_dir = Path(data_dir)
    db.init_schema()

    spatial_repo = PostgresSpatialRepository(db)
    ver_repo = PostgresVerificationRepository(db)
    hist_repo = PostgresHistoricalDemandRepository(db)
    summary = MigrationSummary()

    # 1. Clusters (must precede road_segments for FK)
    clusters_path = data_dir / "sitabuldi_parking_clusters.geojson"
    if clusters_path.exists():
        clusters_fc = json.loads(clusters_path.read_text(encoding="utf-8"))
        for feat in clusters_fc.get("features", []):
            try:
                outcome = spatial_repo.upsert_cluster(feat)
                if outcome == "imported":
                    summary.clusters.imported += 1
                else:
                    summary.clusters.updated += 1
            except Exception:
                summary.clusters.failed += 1

    # 2. Road segments & suitability
    suit_path = data_dir / "sitabuldi_suitability.geojson"
    if not suit_path.exists():
        suit_path = data_dir / "sitabuldi_cluster_segments.geojson"
    if suit_path.exists():
        segs_fc = json.loads(suit_path.read_text(encoding="utf-8"))
        for feat in segs_fc.get("features", []):
            try:
                outcome = spatial_repo.upsert_segment(feat)
                if outcome == "imported":
                    summary.segments.imported += 1
                else:
                    summary.segments.updated += 1
            except Exception:
                summary.segments.failed += 1

    # 3. Verification records
    ver_path = data_dir / "sitabuldi_verifications.json"
    if ver_path.exists():
        raw_ver = json.loads(ver_path.read_text(encoding="utf-8"))
        for sid, rec_dict in raw_ver.get("verifications", {}).items():
            try:
                existed = ver_repo.get(sid) is not None
                ver_repo.upsert(VerificationRecord(**rec_dict))
                if existed:
                    summary.verifications.updated += 1
                else:
                    summary.verifications.imported += 1
            except Exception:
                summary.verifications.failed += 1

    # 4. Occupancy state (sessions, observations, audit_events)
    occ_path = data_dir / "sitabuldi_occupancy_state.json"
    if occ_path.exists():
        raw_occ = json.loads(occ_path.read_text(encoding="utf-8"))
        with db.session_scope() as session:
            for sid, sdict in raw_occ.get("sessions", {}).items():
                try:
                    res = session.execute(
                        text(
                            """
                            INSERT INTO parking_sessions (
                                session_id, segment_id, user_id, vehicle_type,
                                parked_at, departed_at, session_status, confirmation_source, idempotency_key
                            )
                            VALUES (
                                :session_id, :segment_id, :user_id, :vehicle_type,
                                :parked_at, :departed_at, :session_status, :confirmation_source, :idempotency_key
                            )
                            ON CONFLICT (session_id) DO NOTHING
                            """
                        ),
                        sdict,
                    )
                    if res.rowcount:
                        summary.sessions.imported += 1
                    else:
                        summary.sessions.skipped += 1
                except Exception:
                    summary.sessions.failed += 1

            for obs_list in raw_occ.get("observations", {}).values():
                for odict in obs_list:
                    try:
                        res = session.execute(
                            text(
                                """
                                INSERT INTO occupancy_observations (
                                    observation_id, segment_id, source, observed_occupied,
                                    confidence, observed_at, reporter_id, notes
                                )
                                VALUES (
                                    :observation_id, :segment_id, :source, :observed_occupied,
                                    :confidence, :observed_at, :reporter_id, :notes
                                )
                                ON CONFLICT (observation_id) DO NOTHING
                                """
                            ),
                            odict,
                        )
                        if res.rowcount:
                            summary.observations.imported += 1
                        else:
                            summary.observations.skipped += 1
                    except Exception:
                        summary.observations.failed += 1

            for ev in raw_occ.get("audit_log", []):
                try:
                    res = session.execute(
                        text(
                            """
                            INSERT INTO audit_events (event_id, segment_id, event_type, source, timestamp, details)
                            VALUES (:event_id, :segment_id, :event_type, :source, :timestamp, CAST(:details AS jsonb))
                            ON CONFLICT (event_id) DO NOTHING
                            """
                        ),
                        {
                            "event_id": ev["event_id"],
                            "segment_id": ev["segment_id"],
                            "event_type": ev["event_type"],
                            "source": ev["source"],
                            "timestamp": ev["timestamp"],
                            "details": json.dumps(ev.get("details") or {}),
                        },
                    )
                    if res.rowcount:
                        summary.audit_events.imported += 1
                    else:
                        summary.audit_events.skipped += 1
                except Exception:
                    summary.audit_events.failed += 1

    # 5. Historical demand records
    hist_path = data_dir / "sitabuldi_historical_demand.json"
    if hist_path.exists():
        raw_hist = json.loads(hist_path.read_text(encoding="utf-8"))
        for rdict in raw_hist.get("records", []):
            try:
                rec = HistoricalPatternRecord(**rdict)
                with db.session_scope() as session:
                    exists = session.execute(
                        text(
                            """
                            SELECT 1 FROM historical_demand_records
                            WHERE segment_id = :segment_id AND recorded_at = :recorded_at
                            LIMIT 1
                            """
                        ),
                        {"segment_id": rec.segment_id, "recorded_at": rec.recorded_at},
                    ).first()
                if exists:
                    summary.historical_records.skipped += 1
                else:
                    hist_repo.add_record(rec)
                    summary.historical_records.imported += 1
            except Exception:
                summary.historical_records.failed += 1

    return summary


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Migrate ParkEase GeoJSON and JSON datasets into PostgreSQL + PostGIS."
    )
    parser.add_argument(
        "--database-url",
        type=str,
        default=None,
        help="PostgreSQL connection URL (defaults to PARKEASE_DATABASE_URL).",
    )
    parser.add_argument(
        "--data-dir",
        type=Path,
        default=PROCESSED_DATA_DIR,
        help="Directory containing processed GeoJSON and JSON files.",
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    db_url = args.database_url or get_database_url()
    if not db_url:
        raise SystemExit(
            "Error: PARKEASE_DATABASE_URL is not set. Pass --database-url or set the environment variable."
        )

    db = DatabaseManager(db_url)
    try:
        summary = run_migration(db, data_dir=args.data_dir)
        print("PostGIS migration complete:")
        print(json.dumps(summary.as_dict(), indent=2))
    finally:
        db.dispose()


if __name__ == "__main__":
    main()
