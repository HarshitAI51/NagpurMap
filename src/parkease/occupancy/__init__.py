"""Phase 6: Community-driven parking occupancy coordination and geofencing."""

from .coordinator import (
    CapacityExceededError,
    DuplicateEventError,
    OccupancyCoordinator,
    SegmentNotEligibleError,
)
from .geofence import GeofenceConfig, GeofencePing, evaluate_geofence_event
from .models import (
    AuditEvent,
    ClusterAvailability,
    PartnerObservation,
    ParkingSession,
    SegmentAvailability,
)

__all__ = [
    "AuditEvent",
    "CapacityExceededError",
    "ClusterAvailability",
    "DuplicateEventError",
    "GeofenceConfig",
    "GeofencePing",
    "OccupancyCoordinator",
    "PartnerObservation",
    "ParkingSession",
    "SegmentAvailability",
    "SegmentNotEligibleError",
    "evaluate_geofence_event",
]
