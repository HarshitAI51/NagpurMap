"""FastAPI application for ParkEase Phase 4 interactive map."""

from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from parkease.api.map_service import MapDataService
from parkease.config import PROCESSED_DATA_DIR, get_database_url, is_production_env
from parkease.db import (
    DatabaseError,
    DatabaseManager,
    PostgresHistoricalDemandRepository,
    PostgresOccupancyRepository,
    PostgresSpatialRepository,
    PostgresVerificationRepository,
)

logger = logging.getLogger(__name__)
from parkease.demo import DEMO_DATA_DIR, DemoEnvironment
from parkease.intelligence import (
    HistoricalDemandModel,
    IntelligenceSummary,
    ProbabilisticOccupancyEstimator,
)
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
DRIVER_WEB_DIR = Path(__file__).resolve().parents[1] / "web_driver"
HOME_WEB_DIR = Path(__file__).resolve().parents[1] / "web_home"
SHARED_WEB_DIR = Path(__file__).resolve().parents[1] / "web_shared"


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
    history_path: Path = PROCESSED_DATA_DIR / "sitabuldi_historical_demand.json",
    database_url: str | None = None,
    demo_dir: Path = DEMO_DATA_DIR,
) -> FastAPI:
    """Create and configure the ParkEase FastAPI application."""
    application = FastAPI(
        title="ParkEase Geospatial Discovery API",
        version="0.10.0",
        description="Interactive map, suitability verification, occupancy coordination, and probabilistic intelligence API.",
    )
    resolved_db_url = database_url if database_url is not None else get_database_url()
    production_mode = is_production_env()
    db_manager: DatabaseManager | None = None
    spatial_repo: PostgresSpatialRepository | None = None

    service = MapDataService(clusters_path=clusters_path, segments_path=segments_path)
    if production_mode and not resolved_db_url:
        raise RuntimeError(
            "PARKEASE_DATABASE_URL is required in production (PARKEASE_ENV=production or Railway). "
            "Refusing to fall back to JSON storage."
        )

    if resolved_db_url:
        candidate_db = DatabaseManager(resolved_db_url)
        try:
            candidate_db.health_check()
            if production_mode:
                candidate_db.init_schema()
            db_manager = candidate_db
        except DatabaseError as exc:
            candidate_db.dispose()
            if production_mode:
                raise RuntimeError(
                    f"PostgreSQL + PostGIS connection failed in production: {exc}"
                ) from exc
            logger.warning(
                "PARKEASE_DATABASE_URL is configured but PostgreSQL is unreachable (%s). "
                "Falling back to JSON/GeoJSON storage.",
                exc,
            )

    if db_manager is not None:
        spatial_repo = PostgresSpatialRepository(db_manager)
        verification_store: Any = PostgresVerificationRepository(db_manager)
        occ_repo = PostgresOccupancyRepository(db_manager)
        hist_repo = PostgresHistoricalDemandRepository(db_manager)
        coordinator = OccupancyCoordinator(
            verification_store=verification_store,
            state_path=occupancy_state_path,
            repository=occ_repo,
        )
        historical_model = HistoricalDemandModel(
            history_path=history_path,
            repository=hist_repo,
        )
    else:
        verification_store = VerificationStore(store_path=verifications_path)
        coordinator = OccupancyCoordinator(
            verification_store=verification_store,
            state_path=occupancy_state_path,
        )
        historical_model = HistoricalDemandModel(history_path=history_path)

    @application.exception_handler(DatabaseError)
    def handle_database_error(_request: Request, exc: DatabaseError) -> JSONResponse:
        return JSONResponse(
            status_code=503,
            content={"detail": f"Database unavailable: {exc}"},
        )

    estimator = ProbabilisticOccupancyEstimator(
        coordinator=coordinator,
        historical_model=historical_model,
    )
    demo_env = DemoEnvironment(demo_dir=demo_dir)

    if SHARED_WEB_DIR.exists():
        application.mount("/design-static", StaticFiles(directory=str(SHARED_WEB_DIR)), name="design-static")
    if HOME_WEB_DIR.exists():
        application.mount("/home-static", StaticFiles(directory=str(HOME_WEB_DIR)), name="home-static")
    if WEB_DIR.exists():
        application.mount("/static", StaticFiles(directory=str(WEB_DIR)), name="static")
    if DRIVER_WEB_DIR.exists():
        application.mount("/driver-static", StaticFiles(directory=str(DRIVER_WEB_DIR)), name="driver-static")

    @application.get("/", include_in_schema=False)
    def index() -> FileResponse:
        index_file = WEB_DIR / "index.html"
        if not index_file.exists():
            raise HTTPException(status_code=404, detail="Frontend index.html not found")
        return FileResponse(index_file)

    @application.get("/home", include_in_schema=False)
    def home_index() -> FileResponse:
        index_file = HOME_WEB_DIR / "index.html"
        if not index_file.exists():
            raise HTTPException(status_code=404, detail="Home index.html not found")
        return FileResponse(index_file)

    @application.get("/driver", include_in_schema=False)
    def driver_index() -> FileResponse:
        index_file = DRIVER_WEB_DIR / "index.html"
        if not index_file.exists():
            raise HTTPException(status_code=404, detail="Driver index.html not found")
        return FileResponse(index_file)

    @application.get("/health")
    def health() -> JSONResponse:
        if db_manager is not None:
            try:
                db_manager.health_check()
                return JSONResponse(
                    status_code=200,
                    content={
                        "status": "ok",
                        "storage_backend": "postgresql_postgis",
                        "database": "connected",
                    },
                )
            except DatabaseError as exc:
                return JSONResponse(
                    status_code=503,
                    content={
                        "status": "error",
                        "storage_backend": "postgresql_postgis",
                        "database": "unreachable",
                        "detail": str(exc),
                    },
                )
        return JSONResponse(
            status_code=200,
            content={
                "status": "ok",
                "storage_backend": "json_geojson",
                "database": "not_configured",
            },
        )

    @application.get("/api/config/public")
    def get_public_config() -> dict[str, Any]:
        api_key = os.getenv("PARKEASE_GOOGLE_MAPS_API_KEY", "").strip()
        return {
            "google_maps_api_key": api_key,
            "google_maps_configured": bool(api_key),
        }

    @application.get("/api/map/clusters")
    def get_clusters() -> JSONResponse:
        try:
            if spatial_repo is not None:
                return JSONResponse(content=spatial_repo.get_clusters_geojson())
            return JSONResponse(content=service.get_clusters())
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @application.get("/api/map/segments")
    def get_segments() -> JSONResponse:
        try:
            if spatial_repo is not None:
                return JSONResponse(content=spatial_repo.get_segments_geojson())
            return JSONResponse(content=service.get_segments())
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @application.get("/api/map/summary")
    def get_summary() -> dict[str, Any]:
        try:
            if spatial_repo is not None:
                clusters_fc = spatial_repo.get_clusters_geojson()
                segs_fc = spatial_repo.get_segments_geojson()
                assigned = sum(
                    1
                    for f in segs_fc.get("features", [])
                    if f.get("properties", {}).get("assignment_status") == "assigned"
                )
                total_segs = len(segs_fc.get("features", []))
                return {
                    "locality": "Sitabuldi, Nagpur, Maharashtra, India",
                    "verification_status": "UNVERIFIED PARKING CANDIDATES",
                    "total_clusters": len(clusters_fc.get("features", [])),
                    "total_segments": total_segs,
                    "assigned_segments": assigned,
                    "unassigned_segments": total_segs - assigned,
                    "invalid_cluster_geometries": 0,
                    "invalid_segment_geometries": 0,
                    "storage_backend": "postgresql_postgis",
                }
            return service.get_summary()
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    def _load_merged_suitability() -> dict[str, Any]:
        import json as _json

        if spatial_repo is not None:
            fc = spatial_repo.get_segments_geojson()
        else:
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

        if payload.suitability_status == "Legally verified":
            if not payload.legal_parking_permission:
                raise HTTPException(
                    status_code=422,
                    detail="legal_parking_permission must be true when suitability_status is 'Legally verified'.",
                )
            if payload.verified_capacity is None or payload.verified_capacity <= 0:
                raise HTTPException(
                    status_code=422,
                    detail="verified_capacity > 0 is required when marking a segment as Legally verified.",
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
        if spatial_repo is not None:
            clusters_fc = spatial_repo.get_clusters_geojson()
        else:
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

    # --- Phase 7: Probabilistic Parking Intelligence Endpoints ---

    @application.get("/api/intelligence/segments/{segment_id}/estimate")
    def get_segment_intelligence_estimate(
        segment_id: str,
        special_event: str | None = None,
    ) -> dict[str, Any]:
        return estimator.estimate_segment(
            segment_id=segment_id,
            special_event=special_event,
        ).model_dump(mode="json")

    @application.get("/api/intelligence/clusters/{cluster_id}/estimate")
    def get_cluster_intelligence_estimate(
        cluster_id: str,
        special_event: str | None = None,
    ) -> dict[str, Any]:
        if spatial_repo is not None:
            clusters_fc = spatial_repo.get_clusters_geojson()
        else:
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
        return estimator.estimate_cluster(
            cluster_id=cluster_id,
            segment_ids=seg_ids,
            special_event=special_event,
        ).model_dump(mode="json")

    @application.get("/api/intelligence/summary")
    def get_intelligence_summary() -> dict[str, Any]:
        try:
            summary = service.get_summary()
            total_clusters = int(summary.get("total_clusters", 0))
            total_segments = int(summary.get("total_segments", 0))
        except FileNotFoundError:
            total_clusters = 0
            total_segments = 0

        verifications = verification_store.load_all()
        eligible_count = sum(
            1
            for r in verifications.values()
            if r.suitability_status == "Legally verified"
            and r.legal_parking_permission
            and (r.verified_capacity or 0) > 0
        )
        ineligible_count = max(0, total_segments - eligible_count)
        return IntelligenceSummary(
            total_clusters=total_clusters,
            total_segments=total_segments,
            eligible_segments=eligible_count,
            ineligible_segments=ineligible_count,
            historical_records_count=historical_model.record_count,
            source_reliability_config=dict(estimator.config.source_reliability),
            estimates_available=eligible_count > 0,
            status_note=(
                "Live probabilistic estimates active for legally verified segments."
                if eligible_count > 0
                else "Zero legally verified segments; all pilot segments remain unavailable for public estimation."
            ),
        ).model_dump(mode="json")

    @application.get("/api/driver/feed")
    def get_driver_feed() -> dict[str, Any]:
        """Server-side aggregated feed for /driver avoiding N+1 segment requests."""
        if spatial_repo is not None:
            map_summary = get_summary()
            clusters_fc = spatial_repo.get_clusters_geojson()
            suit_fc = _load_merged_suitability()
        else:
            try:
                map_summary = service.get_summary()
                clusters_fc = service.get_clusters()
                suit_fc = _load_merged_suitability()
            except FileNotFoundError as exc:
                raise HTTPException(status_code=404, detail=str(exc)) from exc

        verifications = verification_store.load_all()
        eligible_count = 0

        for feat in suit_fc.get("features", []):
            props = feat.get("properties") or {}
            sid = str(props.get("segment_id", ""))
            ver = verifications.get(sid)
            is_verified = (
                ver is not None
                and ver.suitability_status == "Legally verified"
                and ver.legal_parking_permission
                and (ver.verified_capacity or 0) > 0
            )
            if is_verified:
                eligible_count += 1
                avail = coordinator.get_segment_availability(sid)
                est = estimator.estimate_segment(sid)
                props["live_availability"] = avail.model_dump(mode="json")
                props["live_intelligence"] = est.model_dump(mode="json", exclude={"evidence_records"})
            else:
                props["live_availability"] = None
                props["live_intelligence"] = None

        return {
            "summary": map_summary,
            "clusters": clusters_fc,
            "segments": suit_fc,
            "eligible_segments": eligible_count,
            "estimates_available": eligible_count > 0,
        }

    # --- Isolated Demo Mode Endpoints (Never touch real Sitabuldi data) ---

    @application.get("/api/demo/feed")
    def get_demo_feed() -> dict[str, Any]:
        return demo_env.get_driver_feed()

    @application.post("/api/demo/segments/{segment_id}/verify")
    def verify_demo_segment(segment_id: str, payload: VerificationPayload) -> dict[str, Any]:
        demo_fc = demo_env.get_merged_segments()
        target = next(
            (f for f in demo_fc["features"] if f["properties"]["segment_id"] == segment_id),
            None,
        )
        if target is None:
            raise HTTPException(status_code=404, detail=f"Demo segment not found: {segment_id}")

        if payload.suitability_status == "Legally verified":
            if not payload.legal_parking_permission:
                raise HTTPException(
                    status_code=422,
                    detail="legal_parking_permission must be true when suitability_status is 'Legally verified'.",
                )
            if payload.verified_capacity is None or payload.verified_capacity <= 0:
                raise HTTPException(
                    status_code=422,
                    detail="verified_capacity > 0 is required when marking a segment as Legally verified.",
                )

        rec_kwargs = payload.model_dump(exclude_none=True)
        rec = VerificationRecord(segment_id=segment_id, **rec_kwargs)
        saved = demo_env.verification_store.upsert(rec)
        props = target["properties"]
        updated = assess_single_segment(
            props=props,
            start_degree=int(props.get("start_node_degree", 1)),
            end_degree=int(props.get("end_node_degree", 1)),
            verification=saved,
        )
        return {
            "demo_mode": True,
            "segment_id": segment_id,
            "verification": saved.model_dump(),
            "suitability_status": updated["suitability_status"],
            "map_color_state": updated["map_color_state"],
            "map_color": updated["map_color"],
        }

    @application.post("/api/demo/parking/sessions")
    def start_demo_session(payload: StartSessionPayload) -> dict[str, Any]:
        try:
            session = demo_env.coordinator.start_session(
                segment_id=payload.segment_id,
                user_id=payload.user_id,
                vehicle_type=payload.vehicle_type,
                confirmation_source=payload.confirmation_source,
                idempotency_key=payload.idempotency_key,
            )
            avail = demo_env.coordinator.get_segment_availability(payload.segment_id)
            return {
                "demo_mode": True,
                "session": session.model_dump(mode="json"),
                "availability": avail.model_dump(mode="json"),
            }
        except SegmentNotEligibleError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except (DuplicateEventError, CapacityExceededError) as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @application.post("/api/demo/parking/sessions/{session_id}/departure")
    def depart_demo_session(session_id: str) -> dict[str, Any]:
        try:
            session = demo_env.coordinator.confirm_departure(session_id=session_id)
            avail = demo_env.coordinator.get_segment_availability(session.segment_id)
            return {
                "demo_mode": True,
                "session": session.model_dump(mode="json"),
                "availability": avail.model_dump(mode="json"),
            }
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except DuplicateEventError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @application.post("/api/demo/parking/reports")
    def submit_demo_report(payload: PartnerReportPayload) -> dict[str, Any]:
        try:
            obs = demo_env.coordinator.submit_report(
                segment_id=payload.segment_id,
                source=payload.source,
                observed_occupied=payload.observed_occupied,
                confidence=payload.confidence,
                reporter_id=payload.reporter_id,
                notes=payload.notes,
            )
            avail = demo_env.coordinator.get_segment_availability(payload.segment_id)
            return {
                "demo_mode": True,
                "observation": obs.model_dump(mode="json"),
                "availability": avail.model_dump(mode="json"),
            }
        except SegmentNotEligibleError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc

    @application.post("/api/demo/reset")
    def reset_demo_environment() -> dict[str, Any]:
        return demo_env.reset()

    return application


app = create_app()
