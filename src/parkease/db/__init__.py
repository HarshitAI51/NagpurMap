"""Phase 10: PostgreSQL + PostGIS database foundation and repositories."""

from .engine import DatabaseError, DatabaseManager, create_db_engine
from .repositories import (
    HistoricalDemandRepository,
    OccupancyRepository,
    PostgresHistoricalDemandRepository,
    PostgresOccupancyRepository,
    PostgresSpatialRepository,
    PostgresVerificationRepository,
    SpatialRepository,
    VerificationRepository,
)

__all__ = [
    "DatabaseError",
    "DatabaseManager",
    "HistoricalDemandRepository",
    "OccupancyRepository",
    "PostgresHistoricalDemandRepository",
    "PostgresOccupancyRepository",
    "PostgresSpatialRepository",
    "PostgresVerificationRepository",
    "SpatialRepository",
    "VerificationRepository",
    "create_db_engine",
]
