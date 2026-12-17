"""Stateless GPS geofencing around legally verified parking segments."""

from __future__ import annotations

from pydantic import BaseModel, Field
from pyproj import Transformer
from shapely.geometry import LineString, Point
from shapely.ops import transform

from parkease.config import GEOGRAPHIC_CRS, METRIC_CRS

_TO_METRIC = Transformer.from_crs(GEOGRAPHIC_CRS, METRIC_CRS, always_xy=True)


class GeofenceConfig(BaseModel):
    """Geofence parameters for verified parking zones."""

    buffer_meters: float = Field(default=20.0, gt=0.0)
    departure_hysteresis_meters: float = Field(default=35.0, gt=0.0)
    max_stationary_speed_mps: float = Field(default=0.8, ge=0.0)
    min_dwell_seconds: int = Field(default=45, ge=0)
    max_gps_accuracy_meters: float = Field(default=25.0, gt=0.0)


class GeofencePing(BaseModel):
    """Ephemeral location ping (never persisted as driver location history)."""

    segment_id: str
    lat: float = Field(..., ge=-90.0, le=90.0)
    lon: float = Field(..., ge=-180.0, le=180.0)
    accuracy_meters: float = Field(..., ge=0.0)
    speed_mps: float = Field(default=0.0, ge=0.0)
    dwell_seconds: int = Field(default=0, ge=0)
    previously_parked: bool = False


def evaluate_geofence_event(
    ping: GeofencePing,
    segment_geometry: LineString,
    segment_eligible: bool,
    config: GeofenceConfig | None = None,
) -> dict[str, object]:
    """Evaluate a stateless GPS ping against a verified segment without storing location history."""
    cfg = config or GeofenceConfig()

    if not segment_eligible:
        return {
            "action": "ignore_unverified",
            "prompt_user": False,
            "reason": "Segment is not legally verified for parking.",
        }

    if ping.accuracy_meters > cfg.max_gps_accuracy_meters:
        return {
            "action": "ignore_gps_noise",
            "prompt_user": False,
            "reason": f"GPS accuracy ({ping.accuracy_meters}m) exceeds {cfg.max_gps_accuracy_meters}m threshold.",
        }

    seg_metric = transform(_TO_METRIC.transform, segment_geometry)
    pt_metric = Point(_TO_METRIC.transform(ping.lon, ping.lat))
    distance_m = round(float(seg_metric.distance(pt_metric)), 2)

    if ping.previously_parked:
        if distance_m <= cfg.departure_hysteresis_meters:
            return {
                "action": "stay_in_zone_no_departure",
                "prompt_user": False,
                "distance_meters": distance_m,
                "reason": "Movement remains within verified parking zone hysteresis.",
            }
        return {
            "action": "prompt_departure_confirmation",
            "prompt_user": True,
            "distance_meters": distance_m,
            "reason": "Driver left verified parking zone; request departure confirmation.",
        }

    # Not previously parked: require inside buffer, stationary, and sufficient dwell time
    if distance_m > cfg.buffer_meters:
        return {
            "action": "ignore_outside_zone",
            "prompt_user": False,
            "distance_meters": distance_m,
            "reason": "Location is outside verified segment geofence.",
        }
    if ping.speed_mps > cfg.max_stationary_speed_mps:
        return {
            "action": "ignore_moving",
            "prompt_user": False,
            "distance_meters": distance_m,
            "reason": "Vehicle is moving; not parked.",
        }
    if ping.dwell_seconds < cfg.min_dwell_seconds:
        return {
            "action": "ignore_brief_stop",
            "prompt_user": False,
            "distance_meters": distance_m,
            "reason": "Dwell time below minimum threshold (avoids traffic signal/brief stops).",
        }

    return {
        "action": "prompt_parking_confirmation",
        "prompt_user": True,
        "distance_meters": distance_m,
        "reason": "Stationary inside verified parking zone; prompt driver to confirm parking.",
    }
