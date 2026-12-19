"""Tests for Railway deployment readiness, /health, and production DB strictness."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from parkease.api.app import app, create_app
from parkease.config import get_database_url, is_production_env


def test_health_endpoint_ok_in_local_mode() -> None:
    client = TestClient(app)
    resp = client.get("/health")
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "ok"
    assert body["storage_backend"] in {"json_geojson", "postgresql_postgis"}


def test_database_url_normalizes_postgres_schemes(monkeypatch) -> None:
    monkeypatch.setenv("PARKEASE_DATABASE_URL", "postgres://u:p@db:5432/parkease")
    assert get_database_url() == "postgresql+psycopg://u:p@db:5432/parkease"

    monkeypatch.setenv("PARKEASE_DATABASE_URL", "postgresql://u:p@db:5432/parkease")
    assert get_database_url() == "postgresql+psycopg://u:p@db:5432/parkease"


def test_production_mode_requires_database_url(monkeypatch) -> None:
    monkeypatch.setenv("PARKEASE_ENV", "production")
    monkeypatch.delenv("PARKEASE_DATABASE_URL", raising=False)
    assert is_production_env() is True

    with pytest.raises(RuntimeError, match="PARKEASE_DATABASE_URL is required in production"):
        create_app()


def test_production_mode_fails_fast_when_database_unreachable(monkeypatch) -> None:
    monkeypatch.setenv("RAILWAY_ENVIRONMENT", "production")
    monkeypatch.setenv("PARKEASE_DATABASE_URL", "postgresql+psycopg://bad:bad@127.0.0.1:59999/none")

    with pytest.raises(RuntimeError, match="PostgreSQL \\+ PostGIS connection failed in production"):
        create_app()
