"""Tests for Phase 10 PostgreSQL + PostGIS Integration and JSON fallback."""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from parkease.api.app import create_app
from parkease.config import get_database_url
from parkease.db.engine import DatabaseError, DatabaseManager, SCHEMA_PATH, _split_sql_statements
from parkease.db.repositories import PostgresHistoricalDemandRepository, PostgresVerificationRepository
from parkease.intelligence import HistoricalDemandModel, ProbabilisticOccupancyEstimator
from parkease.occupancy import OccupancyCoordinator
from parkease.suitability.verification_store import VerificationRecord, VerificationStore


def test_schema_sql_contains_all_required_tables_and_postgis_indexes() -> None:
    sql_text = SCHEMA_PATH.read_text(encoding="utf-8")
    statements = _split_sql_statements(sql_text)
    assert len(statements) >= 7

    for table_name in (
        "parking_clusters",
        "road_segments",
        "segment_verifications",
        "parking_sessions",
        "occupancy_observations",
        "audit_events",
        "historical_demand_records",
    ):
        assert f"CREATE TABLE IF NOT EXISTS {table_name}" in sql_text

    assert "CREATE EXTENSION IF NOT EXISTS postgis" in sql_text
    assert "geometry(Polygon, 4326)" in sql_text
    assert "geometry(LineString, 4326)" in sql_text
    assert "USING GIST (geom)" in sql_text
    assert "uq_active_session_user_segment" in sql_text
    assert "idempotency_key TEXT UNIQUE" in sql_text


def test_database_connection_failure_raises_database_error() -> None:
    # Unreachable port -> health_check raises DatabaseError
    db = DatabaseManager("postgresql+psycopg://invalid:invalid@127.0.0.1:59999/nonexistent")
    try:
        with pytest.raises(DatabaseError):
            db.health_check()
    finally:
        db.dispose()


def test_json_fallback_when_database_url_unset(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.delenv("PARKEASE_DATABASE_URL", raising=False)
    assert get_database_url() is None

    clusters_file = tmp_path / "clusters.geojson"
    segments_file = tmp_path / "segments.geojson"
    suit_file = tmp_path / "suitability.geojson"
    ver_file = tmp_path / "verifications.json"
    occ_file = tmp_path / "occupancy.json"
    hist_file = tmp_path / "history.json"

    clusters_file.write_text(json.dumps({"type": "FeatureCollection", "features": []}), encoding="utf-8")
    segments_file.write_text(json.dumps({"type": "FeatureCollection", "features": []}), encoding="utf-8")
    suit_file.write_text(json.dumps({"type": "FeatureCollection", "features": []}), encoding="utf-8")

    fallback_app = create_app(
        clusters_path=clusters_file,
        segments_path=segments_file,
        suitability_path=suit_file,
        verifications_path=ver_file,
        occupancy_state_path=occ_file,
        history_path=hist_file,
    )
    client = TestClient(fallback_app)
    resp = client.get("/api/map/summary")
    assert resp.status_code == 200
    assert resp.json().get("storage_backend") != "postgresql_postgis"


def test_gps_evidence_and_historical_demand_persist_across_restart(tmp_path: Path) -> None:
    ver_store = VerificationStore(tmp_path / "verifications.json")
    ver_store.upsert(
        VerificationRecord(
            segment_id="seg_persist_1",
            suitability_status="Legally verified",
            legal_parking_permission=True,
            verified_capacity=5,
            verification_source="NMC Survey",
        )
    )
    occ_path = tmp_path / "occupancy.json"
    hist_path = tmp_path / "history.json"
    now = datetime(2026, 12, 18, 16, 0, tzinfo=timezone.utc)

    # First instance records GPS evidence and historical demand
    coord1 = OccupancyCoordinator(verification_store=ver_store, state_path=occ_path)
    hist1 = HistoricalDemandModel(history_path=hist_path)
    est1 = ProbabilisticOccupancyEstimator(coordinator=coord1, historical_model=hist1)

    rec = est1.record_gps_evidence(
        segment_id="seg_persist_1",
        estimated_occupied=2,
        confidence=0.75,
        speed_mps=0.1,
        dwell_seconds=90,
        observed_at=now,
        idempotency_key="gps_persist_key",
    )
    assert rec is not None
    hist1.add_observation("seg_persist_1", now, occupied_count=2, verified_capacity=5)

    # Simulated server restart: brand new coordinator, history model, and estimator
    coord2 = OccupancyCoordinator(verification_store=ver_store, state_path=occ_path)
    hist2 = HistoricalDemandModel(history_path=hist_path)
    est2 = ProbabilisticOccupancyEstimator(coordinator=coord2, historical_model=hist2)

    assert coord2.has_observation_key("gps_persist_key") is True
    estimate_after_restart = est2.estimate_segment("seg_persist_1", now=now)
    assert "gps_evidence" in estimate_after_restart.evidence_sources_used
    assert "historical_pattern" in estimate_after_restart.evidence_sources_used
    assert estimate_after_restart.historical_prior_status == "available"


def test_sqlite_repository_transaction_and_crud_without_postgis(tmp_path: Path) -> None:
    """Verify SQLAlchemy transaction & repository CRUD using SQLite (does NOT test PostGIS)."""
    db = DatabaseManager(f"sqlite:///{tmp_path / 'test.db'}")
    try:
        with db.engine.begin() as conn:
            conn.execute(
                text(
                    """
                    CREATE TABLE segment_verifications (
                        segment_id TEXT PRIMARY KEY,
                        suitability_status TEXT NOT NULL,
                        legal_parking_permission BOOLEAN NOT NULL,
                        vehicle_types_permitted TEXT NOT NULL,
                        verified_capacity INTEGER,
                        restrictions TEXT,
                        verification_source TEXT NOT NULL,
                        verification_date TEXT NOT NULL,
                        notes TEXT,
                        evidence TEXT,
                        updated_at TEXT NOT NULL
                    )
                    """
                )
            )
            conn.execute(
                text(
                    """
                    CREATE TABLE historical_demand_records (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        segment_id TEXT NOT NULL,
                        hour_of_day INTEGER NOT NULL,
                        day_of_week INTEGER NOT NULL,
                        is_weekend BOOLEAN NOT NULL,
                        special_event TEXT,
                        occupied_count INTEGER NOT NULL,
                        verified_capacity INTEGER NOT NULL,
                        recorded_at TEXT NOT NULL
                    )
                    """
                )
            )

        hist_repo = PostgresHistoricalDemandRepository(db)
        assert hist_repo.count() == 0

        hist_model = HistoricalDemandModel(repository=hist_repo)
        now = datetime(2026, 12, 18, 10, 0, tzinfo=timezone.utc)
        hist_model.add_observation("seg_sql_1", now, occupied_count=3, verified_capacity=6)
        assert hist_repo.count() == 1
        prior = hist_model.get_prior("seg_sql_1", now)
        assert prior.status == "available"
        assert prior.mean_occupancy_rate == pytest.approx(0.5, rel=1e-3)
    finally:
        db.dispose()


def test_app_selects_postgres_backend_when_env_configured(monkeypatch, tmp_path: Path) -> None:
    """Verify create_app activates PostgreSQL repositories when PARKEASE_DATABASE_URL is set."""
    import importlib

    app_module = importlib.import_module("parkease.api.app")
    monkeypatch.setenv("PARKEASE_DATABASE_URL", "postgresql+psycopg://user:pass@localhost:5432/parkease")
    assert get_database_url() == "postgresql+psycopg://user:pass@localhost:5432/parkease"

    mock_spatial = MagicMock()
    mock_spatial.get_clusters_geojson.return_value = {"type": "FeatureCollection", "features": []}
    mock_spatial.get_segments_geojson.return_value = {"type": "FeatureCollection", "features": []}

    monkeypatch.setattr(app_module.DatabaseManager, "health_check", lambda self: True)
    monkeypatch.setattr(app_module, "PostgresSpatialRepository", lambda db: mock_spatial)
    pg_app = create_app()
    client = TestClient(pg_app)
    resp = client.get("/api/map/summary")
    assert resp.status_code == 200
    assert resp.json()["storage_backend"] == "postgresql_postgis"


@pytest.mark.skipif(
    not os.getenv("PARKEASE_TEST_DATABASE_URL"),
    reason="PARKEASE_TEST_DATABASE_URL not set; skipping live PostgreSQL + PostGIS test.",
)
def test_live_postgres_postgis_migration_and_roundtrip(tmp_path: Path) -> None:
    from scripts.migrate_to_postgis import run_migration

    db_url = os.environ["PARKEASE_TEST_DATABASE_URL"]
    db = DatabaseManager(db_url)
    try:
        summary1 = run_migration(db)
        summary2 = run_migration(db)
        assert summary1.clusters.failed == 0
        assert summary1.segments.failed == 0
        # Second run is idempotent (updated, not duplicated)
        assert summary2.clusters.imported == 0
        assert summary2.segments.imported == 0

        client = TestClient(create_app(database_url=db_url))
        assert client.get("/api/map/clusters").status_code == 200
        assert client.get("/api/driver/feed").status_code == 200
    finally:
        db.dispose()
