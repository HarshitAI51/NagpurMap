"""Configuration models and constants for ParkEase."""

from __future__ import annotations

import os
from pathlib import Path
from pydantic import BaseModel, Field, model_validator


def get_database_url() -> str | None:
    """Return configured PostgreSQL/PostGIS URL from PARKEASE_DATABASE_URL, or None."""
    val = os.getenv("PARKEASE_DATABASE_URL", "").strip()
    if not val:
        return None
    if val.startswith("postgres://"):
        val = "postgresql+psycopg://" + val[len("postgres://"):]
    elif val.startswith("postgresql://"):
        val = "postgresql+psycopg://" + val[len("postgresql://"):]
    return val


def is_production_env() -> bool:
    """Return True when running in production (PARKEASE_ENV=production or Railway)."""
    env = os.getenv("PARKEASE_ENV", "").strip().lower()
    return env == "production" or bool(os.getenv("RAILWAY_ENVIRONMENT", "").strip())


PROJECT_ROOT = Path(__file__).resolve().parents[2]
DATA_DIR = PROJECT_ROOT / "data"
RAW_DATA_DIR = DATA_DIR / "raw"
PROCESSED_DATA_DIR = DATA_DIR / "processed"
REPORTS_DIR = DATA_DIR / "reports"

GEOGRAPHIC_CRS = "EPSG:4326"
METRIC_CRS = "EPSG:32644"

OVERPASS_ENDPOINTS: tuple[str, ...] = (
    "https://overpass-api.de/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
    "https://maps.mail.ru/osm/tools/overpass/api/interpreter",
)

NOMINATIM_SEARCH_URL = "https://nominatim.openstreetmap.org/search"
DEFAULT_USER_AGENT = "ParkEase/0.1.0 (Geospatial Parking Research)"

# Road classifications per Phase 1 specification
CANDIDATE_HIGHWAY_TYPES: frozenset[str] = frozenset(
    {
        "residential",
        "living_street",
        "unclassified",
    }
)

REVIEW_HIGHWAY_TYPES: frozenset[str] = frozenset(
    {
        "service",
    }
)

EXCLUDED_HIGHWAY_TYPES: frozenset[str] = frozenset(
    {
        "motorway",
        "motorway_link",
        "trunk",
        "trunk_link",
        "primary",
        "primary_link",
        "secondary",
        "secondary_link",
        "tertiary",
        "tertiary_link",
        "pedestrian",
        "footway",
        "cycleway",
        "path",
        "steps",
        "track",
        "bridleway",
        "construction",
        "proposed",
        "corridor",
        "raceway",
        "busway",
        "bus_guideway",
    }
)


class BoundingBox(BaseModel):
    """Geographic bounding box in WGS84 (EPSG:4326)."""

    south: float = Field(..., ge=-90.0, le=90.0)
    west: float = Field(..., ge=-180.0, le=180.0)
    north: float = Field(..., ge=-90.0, le=90.0)
    east: float = Field(..., ge=-180.0, le=180.0)

    @model_validator(mode="after")
    def validate_bounds(self) -> "BoundingBox":
        if self.south >= self.north:
            raise ValueError(f"south ({self.south}) must be less than north ({self.north})")
        if self.west >= self.east:
            raise ValueError(f"west ({self.west}) must be less than east ({self.east})")
        return self

    def to_overpass_str(self) -> str:
        """Return Overpass-formatted (south,west,north,east) string."""
        return f"{self.south:.6f},{self.west:.6f},{self.north:.6f},{self.east:.6f}"


class LocalityConfig(BaseModel):
    """Configuration for a target extraction locality."""

    slug: str
    display_name: str
    bbox: BoundingBox | None = None
    osm_query_name: str | None = None


SITABULDI_PILOT = LocalityConfig(
    slug="sitabuldi_nagpur",
    display_name="Sitabuldi, Nagpur, Maharashtra, India",
    bbox=BoundingBox(
        south=21.1365,
        west=79.0760,
        north=21.1495,
        east=79.0915,
    ),
    osm_query_name="Sitabuldi, Nagpur, Maharashtra, India",
)
