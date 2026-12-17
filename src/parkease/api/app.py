"""FastAPI application for ParkEase Phase 4 interactive map."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from parkease.api.map_service import MapDataService
from parkease.config import PROCESSED_DATA_DIR
from parkease.occupancy import (
    CapacityExceededError,
    DuplicateEventError,
    OccupancyCoordinator,
    SegmentNotEligibleError,
)
from parkease.occupancy.models import ConfirmationSource, ReportSource
from parkease.suitability.assessor import assess_single_segment
from parkease.suitability.verification_store import (
    SuitabilityStatus,
    VerificationRecord,
    VerificationStore,
)

WEB_DIR = Path(__file__).resolve().parents[1] / "web"


class VerificationPayload(BaseModel):
    """Request body for administrator field verification of a road segment."""

    suitability_status: SuitabilityStatus
    legal_parking_permission: bool = False
    vehicle_types_permitted: list[str] = Field(default_factory=list)
    verified_capacity: int | None = Field(default=None, ge=0)
    restrictions: str | None = None
    verification_source: str = Field(..., min_length=1)
    verification_date: str | None = None
    notes: str | None = None
    evidence: str | None = None


class StartSessionPayload(BaseModel):
    segment_id: str
    user_id: str = Field(..., min_length=1)
    vehicle_type: str = "car"
    confirmation_source: ConfirmationSource = "driver_app"
    idempotency_key: str | None = None


class PartnerReportPayload(BaseModel):
    segment_id: str
    source: ReportSource
    observed_occupied: int = Field(..., ge=0)
    confidence: float = Field(..., ge=0.0, le=1.0)
    reporter_id: str = Field(..., min_length=1)
    notes: str | None = None


def create_app(
    clusters_path: Path = PROCESSED_DATA_DIR / "sitabuldi_parking_clusters.geojson",
    segments_path: Path = PROCESSED_DATA_DIR / "sitabuldi_cluster_segments.geojson",
    suitability_path: Path = PROCESSED_DATA_DIR / "sitabuldi_suitability.geojson",
    verifications_path: Path = PROCESSED_DATA_DIR / "sitabuldi_verifications.json",
    occupancy_state_path: Path = PROCESSED_DATA_DIR / "sitabuldi_occupancy_state.json",
) -> FastAPI:
    """Create and configure the ParkEase FastAPI application."""
    application = FastAPI(
        title="ParkEase Geospatial Discovery API",
        version="0.6.0",
        description="Interactive map, suitability verification, and occupancy coordination API.",
    )
    service = MapDataService(clusters_path=clusters_path, segments_path=segments_path)
    verification_store = VerificationStore(store_path=verifications_path)
    coordinator = OccupancyCoordinator(
        verification_store=verification_store,
        state_path=occupancy_state_path,
    )

    if WEB_DIR.exists():
        application.mount("/static", StaticFiles(directory=str(WEB_DIR)), name="static")

    @application.get("/", include_in_schema=False)
    def index() -> FileResponse:
        index_file = WEB_DIR / "index.html"
        if not index_file.exists():
            raise HTTPException(status_code=404, detail="Frontend index.html not found")
        return FileResponse(index_file)

    @application.get("/api/map/clusters")
    def get_clusters() -> JSONResponse:
        try:
            return JSONResponse(content=service.get_clusters())
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @application.get("/api/map/segments")
    def get_segments() -> JSONResponse:
        try:
            return JSONResponse(content=service.get_segments())
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @application.get("/api/map/summary")
    def get_summary() -> dict[str, Any]:
        try:
            return service.get_summary()
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    def _load_merged_suitability() -> dict[str, Any]:
        import json as _json

        if not Path(suitability_path).exists():
            raise FileNotFoundError(f"Suitability GeoJSON not found: {suitability_path}")
        fc = _json.loads(Path(suitability_path).read_text(encoding="utf-8"))
        verifications = verification_store.load_all()
        for feat in fc.get("features", []):
            props = feat.get("properties", {})
            sid = str(props.get("segment_id", ""))
            if sid in verifications:
                updated = assess_single_segment(
                    props=props,
                    start_degree=int(props.get("start_node_degree", 1)),
                    end_degree=int(props.get("end_node_degree", 1)),
                    verification=verifications[sid],
                )
                feat["properties"] = {**props, **updated}
        return fc

    @application.get("/api/suitability/segments")
    def get_suitability_segments() -> JSONResponse:
        try:
            return JSONResponse(content=_load_merged_suitability())
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @application.get("/api/suitability/summary")
    def get_suitability_summary() -> dict[str, Any]:
        from collections import Counter as _Counter

        try:
            fc = _load_merged_suitability()
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

        status_counts: _Counter[str] = _Counter()
        color_counts: _Counter[str] = _Counter()
        for feat in fc.get("features", []):
            p = feat.get("properties", {})
            status_counts[str(p.get("suitability_status", "Needs more information"))] += 1
            color_counts[str(p.get("map_color_state", "grey"))] += 1
        return {
            "total_segments": len(fc.get("features", [])),
            "status_counts": dict(status_counts),
            "map_state_counts": dict(color_counts),
        }

    @application.post("/api/segments/{segment_id}/verify")
    def verify_segment(segment_id: str, payload: VerificationPayload) -> dict[str, Any]:
        try:
            fc = _load_merged_suitability()
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

        target_feat = next(
            (f for f in fc.get("features", []) if f.get("properties", {}).get("segment_id") == segment_id),
            None,
        )
        if target_feat is None:
            raise HTTPException(status_code=404, detail=f"Segment not found: {segment_id}")

        if (
            payload.suitability_status == "Legally verified"
            and payload.legal_parking_permission
            and (payload.verified_capacity is None or payload.verified_capacity <= 0)
        ):
            raise HTTPException(
                status_code=422,
                detail="verified_capacity > 0 is required when marking a segment as Legally verified with permission.",
            )

        rec_kwargs = payload.model_dump(exclude_none=True)
        rec = VerificationRecord(segment_id=segment_id, **rec_kwargs)
        saved = verification_store.upsert(rec)

        props = target_feat["properties"]
        updated = assess_single_segment(
            props=props,
            start_degree=int(props.get("start_node_degree", 1)),
            end_degree=int(props.get("end_node_degree", 1)),
            verification=saved,
        )
        return {
            "segment_id": segment_id,
            "verification": saved.model_dump(),
            "suitability_status": updated["suitability_status"],
            "map_color_state": updated["map_color_state"],
            "map_color": updated["map_color"],
        }

    # --- Phase 6: Occupancy Coordination Endpoints ---

    @application.post("/api/parking/sessions")
    def start_parking_session(payload: StartSessionPayload) -> dict[str, Any]:
        try:
            session = coordinator.start_session(
                segment_id=payload.segment_id,
                user_id=payload.user_id,
                vehicle_type=payload.vehicle_type,
                confirmation_source=payload.confirmation_source,
                idempotency_key=payload.idempotency_key,
            )
            avail = coordinator.get_segment_availability(payload.segment_id)
            return {
                "session": session.model_dump(mode="json"),
                "availability": avail.model_dump(mode="json"),
            }
        except SegmentNotEligibleError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except DuplicateEventError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except CapacityExceededError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @application.post("/api/parking/sessions/{session_id}/departure")
    def depart_parking_session(session_id: str) -> dict[str, Any]:
        try:
            session = coordinator.confirm_departure(session_id=session_id)
            avail = coordinator.get_segment_availability(session.segment_id)
            return {
                "session": session.model_dump(mode="json"),
                "availability": avail.model_dump(mode="json"),
            }
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except DuplicateEventError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @application.post("/api/parking/reports")
    def submit_partner_report(payload: PartnerReportPayload) -> dict[str, Any]:
        try:
            obs = coordinator.submit_report(
                segment_id=payload.segment_id,
                source=payload.source,
                observed_occupied=payload.observed_occupied,
                confidence=payload.confidence,
                reporter_id=payload.reporter_id,
                notes=payload.notes,
            )
            avail = coordinator.get_segment_availability(payload.segment_id)
            return {
                "observation": obs.model_dump(mode="json"),
                "availability": avail.model_dump(mode="json"),
            }
        except SegmentNotEligibleError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc

    @application.get("/api/parking/segments/{segment_id}/availability")
    def get_segment_availability(segment_id: str) -> dict[str, Any]:
        avail = coordinator.get_segment_availability(segment_id)
        return avail.model_dump(mode="json")

    @application.get("/api/parking/clusters/{cluster_id}/availability")
    def get_cluster_availability(cluster_id: str) -> dict[str, Any]:
        try:
            clusters_fc = service.get_clusters()
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        target = next(
            (f for f in clusters_fc.get("features", []) if f.get("properties", {}).get("cluster_id") == cluster_id),
            None,
        )
        if target is None:
            raise HTTPException(status_code=404, detail=f"Cluster not found: {cluster_id}")
        seg_ids = list(target["properties"].get("segment_ids", []))
        return coordinator.get_cluster_availability(cluster_id, seg_ids).model_dump(mode="json")

    return application


app = create_app()
