"""Repository interfaces and PostgreSQL + PostGIS implementations."""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Protocol

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from parkease.db.engine import DatabaseManager
from parkease.intelligence.models import HistoricalPatternRecord
from parkease.occupancy.models import (
    AuditEvent,
    PartnerObservation,
    ParkingSession,
    utc_now,
)
from parkease.suitability.verification_store import VerificationRecord


class VerificationRepository(Protocol):
    """Persistence contract for administrator segment verifications."""

    def load_all(self) -> dict[str, VerificationRecord]: ...
    def get(self, segment_id: str) -> VerificationRecord | None: ...
    def upsert(self, record: VerificationRecord) -> VerificationRecord: ...


class OccupancyRepository(Protocol):
    """Persistence contract for parking sessions, observations, and audit events."""

    def get_active_sessions(self, segment_id: str) -> list[ParkingSession]: ...
    def get_stale_sessions(self, segment_id: str) -> list[ParkingSession]: ...
    def get_observations(
        self, segment_id: str, source: str | None = None
    ) -> list[PartnerObservation]: ...
    def has_observation_key(self, idempotency_key: str) -> bool: ...
    def create_session_atomic(
        self,
        session: ParkingSession,
        verified_capacity: int,
    ) -> ParkingSession: ...
    def depart_session(
        self,
        session_id: str,
        departed_at: datetime,
    ) -> ParkingSession: ...
    def expire_stale_sessions(
        self,
        now: datetime,
        stale_minutes: int,
        expire_minutes: int,
    ) -> int: ...
    def add_observation(
        self,
        observation: PartnerObservation,
        idempotency_key: str | None = None,
    ) -> PartnerObservation: ...
    def append_audit_event(self, event: AuditEvent) -> None: ...
    def get_audit_events(self, segment_id: str | None = None) -> list[AuditEvent]: ...


class HistoricalDemandRepository(Protocol):
    """Persistence contract for historical demand records."""

    def count(self) -> int: ...
    def add_record(self, record: HistoricalPatternRecord) -> None: ...
    def get_records_for_segment(
        self, segment_id: str
    ) -> list[HistoricalPatternRecord]: ...


class SpatialRepository(Protocol):
    """Persistence contract for PostGIS clusters and road segments."""

    def get_clusters_geojson(self) -> dict[str, Any]: ...
    def get_segments_geojson(self) -> dict[str, Any]: ...


class PostgresVerificationRepository:
    """PostgreSQL implementation of VerificationRepository."""

    def __init__(self, db: DatabaseManager) -> None:
        self.db = db

    def load_all(self) -> dict[str, VerificationRecord]:
        sql = text(
            """
            SELECT segment_id, suitability_status, legal_parking_permission,
                   vehicle_types_permitted, verified_capacity, restrictions,
                   verification_source, verification_date, notes, evidence, updated_at
            FROM segment_verifications
            """
        )
        with self.db.session_scope() as session:
            rows = session.execute(sql).mappings().all()
        result: dict[str, VerificationRecord] = {}
        for r in rows:
            vtypes = r["vehicle_types_permitted"]
            if isinstance(vtypes, str):
                vtypes = json.loads(vtypes)
            vdate = r["verification_date"]
            uat = r["updated_at"]
            result[str(r["segment_id"])] = VerificationRecord(
                segment_id=str(r["segment_id"]),
                suitability_status=r["suitability_status"],
                legal_parking_permission=bool(r["legal_parking_permission"]),
                vehicle_types_permitted=list(vtypes or []),
                verified_capacity=r["verified_capacity"],
                restrictions=r["restrictions"],
                verification_source=r["verification_source"],
                verification_date=vdate.isoformat() if hasattr(vdate, "isoformat") else str(vdate),
                notes=r["notes"],
                evidence=r["evidence"],
                updated_at=uat.isoformat() if hasattr(uat, "isoformat") else str(uat),
            )
        return result

    def get(self, segment_id: str) -> VerificationRecord | None:
        sql = text(
            """
            SELECT segment_id, suitability_status, legal_parking_permission,
                   vehicle_types_permitted, verified_capacity, restrictions,
                   verification_source, verification_date, notes, evidence, updated_at
            FROM segment_verifications
            WHERE segment_id = :segment_id
            """
        )
        with self.db.session_scope() as session:
            r = session.execute(sql, {"segment_id": segment_id}).mappings().first()
        if r is None:
            return None
        vtypes = r["vehicle_types_permitted"]
        if isinstance(vtypes, str):
            vtypes = json.loads(vtypes)
        vdate = r["verification_date"]
        uat = r["updated_at"]
        return VerificationRecord(
            segment_id=str(r["segment_id"]),
            suitability_status=r["suitability_status"],
            legal_parking_permission=bool(r["legal_parking_permission"]),
            vehicle_types_permitted=list(vtypes or []),
            verified_capacity=r["verified_capacity"],
            restrictions=r["restrictions"],
            verification_source=r["verification_source"],
            verification_date=vdate.isoformat() if hasattr(vdate, "isoformat") else str(vdate),
            notes=r["notes"],
            evidence=r["evidence"],
            updated_at=uat.isoformat() if hasattr(uat, "isoformat") else str(uat),
        )

    def upsert(self, record: VerificationRecord) -> VerificationRecord:
        record.updated_at = datetime.now(timezone.utc).isoformat()
        sql = text(
            """
            INSERT INTO segment_verifications (
                segment_id, suitability_status, legal_parking_permission,
                vehicle_types_permitted, verified_capacity, restrictions,
                verification_source, verification_date, notes, evidence, updated_at
            )
            VALUES (
                :segment_id, :suitability_status, :legal_parking_permission,
                CAST(:vehicle_types_permitted AS jsonb), :verified_capacity, :restrictions,
                :verification_source, CAST(:verification_date AS date), :notes, :evidence,
                CAST(:updated_at AS timestamptz)
            )
            ON CONFLICT (segment_id) DO UPDATE SET
                suitability_status = EXCLUDED.suitability_status,
                legal_parking_permission = EXCLUDED.legal_parking_permission,
                vehicle_types_permitted = EXCLUDED.vehicle_types_permitted,
                verified_capacity = EXCLUDED.verified_capacity,
                restrictions = EXCLUDED.restrictions,
                verification_source = EXCLUDED.verification_source,
                verification_date = EXCLUDED.verification_date,
                notes = EXCLUDED.notes,
                evidence = EXCLUDED.evidence,
                updated_at = EXCLUDED.updated_at
            """
        )
        with self.db.session_scope() as session:
            session.execute(
                sql,
                {
                    "segment_id": record.segment_id,
                    "suitability_status": record.suitability_status,
                    "legal_parking_permission": record.legal_parking_permission,
                    "vehicle_types_permitted": json.dumps(record.vehicle_types_permitted),
                    "verified_capacity": record.verified_capacity,
                    "restrictions": record.restrictions,
                    "verification_source": record.verification_source,
                    "verification_date": record.verification_date,
                    "notes": record.notes,
                    "evidence": record.evidence,
                    "updated_at": record.updated_at,
                },
            )
        return record


class PostgresOccupancyRepository:
    """PostgreSQL implementation of OccupancyRepository with row-level locking."""

    def __init__(self, db: DatabaseManager) -> None:
        self.db = db

    def get_active_sessions(self, segment_id: str) -> list[ParkingSession]:
        return self._fetch_sessions(segment_id, "active")

    def get_stale_sessions(self, segment_id: str) -> list[ParkingSession]:
        return self._fetch_sessions(segment_id, "stale_review")

    def _fetch_sessions(self, segment_id: str, status: str) -> list[ParkingSession]:
        sql = text(
            """
            SELECT session_id, segment_id, user_id, vehicle_type,
                   parked_at, departed_at, session_status, confirmation_source, idempotency_key
            FROM parking_sessions
            WHERE segment_id = :segment_id AND session_status = :status
            ORDER BY parked_at ASC
            """
        )
        with self.db.session_scope() as session:
            rows = (
                session.execute(sql, {"segment_id": segment_id, "status": status})
                .mappings()
                .all()
            )
        return [ParkingSession(**dict(r)) for r in rows]

    def get_observations(
        self, segment_id: str, source: str | None = None
    ) -> list[PartnerObservation]:
        base = """
            SELECT observation_id, segment_id, source, observed_occupied,
                   confidence, observed_at, reporter_id, notes
            FROM occupancy_observations
            WHERE segment_id = :segment_id
        """
        params: dict[str, Any] = {"segment_id": segment_id}
        if source is not None:
            base += " AND source = :source"
            params["source"] = source
        base += " ORDER BY observed_at ASC"

        with self.db.session_scope() as session:
            rows = session.execute(text(base), params).mappings().all()
        return [PartnerObservation(**dict(r)) for r in rows]

    def has_observation_key(self, idempotency_key: str) -> bool:
        sql = text(
            "SELECT 1 FROM occupancy_observations WHERE idempotency_key = :key LIMIT 1"
        )
        with self.db.session_scope() as session:
            return session.execute(sql, {"key": idempotency_key}).first() is not None

    def create_session_atomic(
        self,
        parking_session: ParkingSession,
        verified_capacity: int,
    ) -> ParkingSession:
        """Atomically lock the segment verification row, verify capacity, and insert session."""
        from parkease.occupancy.coordinator import CapacityExceededError, DuplicateEventError

        with self.db.session_scope() as session:
            # Row-level lock serializes concurrent inserts for the same segment
            session.execute(
                text(
                    "SELECT segment_id FROM segment_verifications WHERE segment_id = :sid FOR UPDATE"
                ),
                {"sid": parking_session.segment_id},
            ).first()

            active_count = session.execute(
                text(
                    "SELECT COUNT(*) FROM parking_sessions WHERE segment_id = :sid AND session_status = 'active'"
                ),
                {"sid": parking_session.segment_id},
            ).scalar_one()

            if int(active_count) >= verified_capacity:
                raise CapacityExceededError(
                    f"Segment {parking_session.segment_id!r} is at verified capacity ({verified_capacity})."
                )

            try:
                session.execute(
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
                        """
                    ),
                    parking_session.model_dump(),
                )
            except IntegrityError as exc:
                raise DuplicateEventError(
                    f"Duplicate active session or idempotency_key for segment {parking_session.segment_id!r}"
                ) from exc

        return parking_session

    def depart_session(self, session_id: str, departed_at: datetime) -> ParkingSession:
        from parkease.occupancy.coordinator import DuplicateEventError

        with self.db.session_scope() as session:
            row = (
                session.execute(
                    text(
                        """
                        SELECT session_id, segment_id, user_id, vehicle_type,
                               parked_at, departed_at, session_status, confirmation_source, idempotency_key
                        FROM parking_sessions
                        WHERE session_id = :sid
                        FOR UPDATE
                        """
                    ),
                    {"sid": session_id},
                )
                .mappings()
                .first()
            )
            if row is None:
                raise KeyError(f"Session not found: {session_id}")
            if row["session_status"] == "departed":
                raise DuplicateEventError(f"Session {session_id!r} already departed.")

            session.execute(
                text(
                    """
                    UPDATE parking_sessions
                    SET departed_at = :departed_at, session_status = 'departed'
                    WHERE session_id = :sid
                    """
                ),
                {"departed_at": departed_at, "sid": session_id},
            )
            updated = dict(row)
            updated["departed_at"] = departed_at
            updated["session_status"] = "departed"
            return ParkingSession(**updated)

    def expire_stale_sessions(
        self,
        now: datetime,
        stale_minutes: int,
        expire_minutes: int,
    ) -> int:
        stale_cutoff = now - timedelta(minutes=stale_minutes)
        expire_cutoff = now - timedelta(minutes=expire_minutes)
        with self.db.session_scope() as session:
            res_exp = session.execute(
                text(
                    """
                    UPDATE parking_sessions
                    SET session_status = 'expired'
                    WHERE session_status IN ('active', 'stale_review')
                      AND parked_at <= :expire_cutoff
                    """
                ),
                {"expire_cutoff": expire_cutoff},
            )
            res_stale = session.execute(
                text(
                    """
                    UPDATE parking_sessions
                    SET session_status = 'stale_review'
                    WHERE session_status = 'active'
                      AND parked_at <= :stale_cutoff
                      AND parked_at > :expire_cutoff
                    """
                ),
                {"stale_cutoff": stale_cutoff, "expire_cutoff": expire_cutoff},
            )
            return int((res_exp.rowcount or 0) + (res_stale.rowcount or 0))

    def add_observation(
        self,
        observation: PartnerObservation,
        idempotency_key: str | None = None,
    ) -> PartnerObservation:
        with self.db.session_scope() as session:
            session.execute(
                text(
                    """
                    INSERT INTO occupancy_observations (
                        observation_id, segment_id, source, observed_occupied,
                        confidence, observed_at, reporter_id, notes, idempotency_key
                    )
                    VALUES (
                        :observation_id, :segment_id, :source, :observed_occupied,
                        :confidence, :observed_at, :reporter_id, :notes, :idempotency_key
                    )
                    """
                ),
                {**observation.model_dump(), "idempotency_key": idempotency_key},
            )
        return observation

    def append_audit_event(self, event: AuditEvent) -> None:
        with self.db.session_scope() as session:
            session.execute(
                text(
                    """
                    INSERT INTO audit_events (event_id, segment_id, event_type, source, timestamp, details)
                    VALUES (:event_id, :segment_id, :event_type, :source, :timestamp, CAST(:details AS jsonb))
                    """
                ),
                {
                    "event_id": event.event_id,
                    "segment_id": event.segment_id,
                    "event_type": event.event_type,
                    "source": event.source,
                    "timestamp": event.timestamp,
                    "details": json.dumps(event.details),
                },
            )

    def get_audit_events(self, segment_id: str | None = None) -> list[AuditEvent]:
        sql = "SELECT event_id, segment_id, event_type, source, timestamp, details FROM audit_events"
        params: dict[str, Any] = {}
        if segment_id is not None:
            sql += " WHERE segment_id = :segment_id"
            params["segment_id"] = segment_id
        sql += " ORDER BY timestamp ASC"
        with self.db.session_scope() as session:
            rows = session.execute(text(sql), params).mappings().all()
        events: list[AuditEvent] = []
        for r in rows:
            d = dict(r)
            if isinstance(d["details"], str):
                d["details"] = json.loads(d["details"])
            events.append(AuditEvent(**d))
        return events


class PostgresHistoricalDemandRepository:
    """PostgreSQL implementation of HistoricalDemandRepository."""

    def __init__(self, db: DatabaseManager) -> None:
        self.db = db

    def count(self) -> int:
        with self.db.session_scope() as session:
            return int(session.execute(text("SELECT COUNT(*) FROM historical_demand_records")).scalar_one())

    def add_record(self, record: HistoricalPatternRecord) -> None:
        with self.db.session_scope() as session:
            session.execute(
                text(
                    """
                    INSERT INTO historical_demand_records (
                        segment_id, hour_of_day, day_of_week, is_weekend,
                        special_event, occupied_count, verified_capacity, recorded_at
                    )
                    VALUES (
                        :segment_id, :hour_of_day, :day_of_week, :is_weekend,
                        :special_event, :occupied_count, :verified_capacity, :recorded_at
                    )
                    """
                ),
                record.model_dump(),
            )

    def get_records_for_segment(self, segment_id: str) -> list[HistoricalPatternRecord]:
        with self.db.session_scope() as session:
            rows = (
                session.execute(
                    text(
                        """
                        SELECT segment_id, hour_of_day, day_of_week, is_weekend,
                               special_event, occupied_count, verified_capacity, recorded_at
                        FROM historical_demand_records
                        WHERE segment_id = :segment_id
                        ORDER BY recorded_at ASC
                        """
                    ),
                    {"segment_id": segment_id},
                )
                .mappings()
                .all()
            )
        return [HistoricalPatternRecord(**dict(r)) for r in rows]


class PostgresSpatialRepository:
    """PostGIS implementation for reading/writing clusters and road segments."""

    def __init__(self, db: DatabaseManager) -> None:
        self.db = db

    def upsert_cluster(self, feature: dict[str, Any], locality_slug: str = "sitabuldi_nagpur") -> str:
        props = feature.get("properties") or {}
        geom_json = json.dumps(feature["geometry"])
        cid = str(props["cluster_id"])
        sql = text(
            """
            INSERT INTO parking_clusters (
                cluster_id, cluster_name, locality_slug, segment_ids,
                segment_count, total_road_length_meters, connectivity_score,
                cluster_status, metadata, geom
            )
            VALUES (
                :cluster_id, :cluster_name, :locality_slug, CAST(:segment_ids AS jsonb),
                :segment_count, :total_road_length_meters, :connectivity_score,
                :cluster_status, CAST(:metadata AS jsonb),
                ST_SetSRID(ST_GeomFromGeoJSON(:geom_json), 4326)
            )
            ON CONFLICT (cluster_id) DO UPDATE SET
                cluster_name = EXCLUDED.cluster_name,
                segment_ids = EXCLUDED.segment_ids,
                segment_count = EXCLUDED.segment_count,
                total_road_length_meters = EXCLUDED.total_road_length_meters,
                connectivity_score = EXCLUDED.connectivity_score,
                cluster_status = EXCLUDED.cluster_status,
                metadata = EXCLUDED.metadata,
                geom = EXCLUDED.geom
            """
        )
        with self.db.session_scope() as session:
            existing = session.execute(
                text("SELECT 1 FROM parking_clusters WHERE cluster_id = :cid"),
                {"cid": cid},
            ).first()
            session.execute(
                sql,
                {
                    "cluster_id": cid,
                    "cluster_name": props.get("cluster_name") or cid,
                    "locality_slug": locality_slug,
                    "segment_ids": json.dumps(props.get("segment_ids", [])),
                    "segment_count": int(props.get("segment_count", 0)),
                    "total_road_length_meters": float(props.get("total_road_length_meters", 0.0)),
                    "connectivity_score": props.get("connectivity_score"),
                    "cluster_status": props.get("cluster_status", "unverified_candidate_cluster"),
                    "metadata": json.dumps(props),
                    "geom_json": geom_json,
                },
            )
        return "updated" if existing else "imported"

    def upsert_segment(self, feature: dict[str, Any]) -> str:
        props = feature.get("properties") or {}
        geom_json = json.dumps(feature["geometry"])
        sid = str(props["segment_id"])
        sql = text(
            """
            INSERT INTO road_segments (
                segment_id, osm_id, cluster_id, cluster_name, road_name, highway,
                length_meters, start_node, end_node, oneway,
                start_node_degree, end_node_degree, assignment_status,
                suitability_score, auto_suitability_status, osm_tags,
                missing_data_fields, properties, geom
            )
            VALUES (
                :segment_id, :osm_id, :cluster_id, :cluster_name, :road_name, :highway,
                :length_meters, :start_node, :end_node, :oneway,
                :start_node_degree, :end_node_degree, :assignment_status,
                :suitability_score, :auto_suitability_status, CAST(:osm_tags AS jsonb),
                CAST(:missing_data_fields AS jsonb), CAST(:properties AS jsonb),
                ST_SetSRID(ST_GeomFromGeoJSON(:geom_json), 4326)
            )
            ON CONFLICT (segment_id) DO UPDATE SET
                osm_id = EXCLUDED.osm_id,
                cluster_id = EXCLUDED.cluster_id,
                cluster_name = EXCLUDED.cluster_name,
                road_name = EXCLUDED.road_name,
                highway = EXCLUDED.highway,
                length_meters = EXCLUDED.length_meters,
                start_node_degree = EXCLUDED.start_node_degree,
                end_node_degree = EXCLUDED.end_node_degree,
                assignment_status = EXCLUDED.assignment_status,
                suitability_score = EXCLUDED.suitability_score,
                auto_suitability_status = EXCLUDED.auto_suitability_status,
                osm_tags = EXCLUDED.osm_tags,
                missing_data_fields = EXCLUDED.missing_data_fields,
                properties = EXCLUDED.properties,
                geom = EXCLUDED.geom,
                updated_at = now()
            """
        )
        with self.db.session_scope() as session:
            existing = session.execute(
                text("SELECT 1 FROM road_segments WHERE segment_id = :sid"),
                {"sid": sid},
            ).first()
            session.execute(
                sql,
                {
                    "segment_id": sid,
                    "osm_id": int(props["osm_id"]),
                    "cluster_id": props.get("cluster_id"),
                    "cluster_name": props.get("cluster_name"),
                    "road_name": props.get("road_name"),
                    "highway": str(props.get("highway", "residential")),
                    "length_meters": float(props.get("length_meters", 1.0)),
                    "start_node": str(props.get("start_node", "")),
                    "end_node": str(props.get("end_node", "")),
                    "oneway": str(props.get("oneway", "no")),
                    "start_node_degree": int(props.get("start_node_degree", 1)),
                    "end_node_degree": int(props.get("end_node_degree", 1)),
                    "assignment_status": str(props.get("assignment_status", "unassigned")),
                    "suitability_score": float(props.get("suitability_score", 0.0)),
                    "auto_suitability_status": str(
                        props.get("auto_suitability_status", props.get("suitability_status", "Needs more information"))
                    ),
                    "osm_tags": json.dumps(props.get("osm_tags") or {}),
                    "missing_data_fields": json.dumps(props.get("missing_data_fields") or []),
                    "properties": json.dumps(props),
                    "geom_json": geom_json,
                },
            )
        return "updated" if existing else "imported"

    def get_clusters_geojson(self) -> dict[str, Any]:
        from parkease.api.map_service import VERIFICATION_DISCLAIMER, cluster_color_from_id

        sql = text(
            """
            SELECT cluster_id, cluster_name, segment_ids, segment_count,
                   total_road_length_meters, connectivity_score, cluster_status,
                   ST_AsGeoJSON(geom) AS geom_json
            FROM parking_clusters
            ORDER BY cluster_id
            """
        )
        with self.db.session_scope() as session:
            rows = session.execute(sql).mappings().all()

        features: list[dict[str, Any]] = []
        for r in rows:
            cid = str(r["cluster_id"])
            seg_ids = r["segment_ids"]
            if isinstance(seg_ids, str):
                seg_ids = json.loads(seg_ids)
            features.append(
                {
                    "type": "Feature",
                    "geometry": json.loads(r["geom_json"]),
                    "properties": {
                        "cluster_id": cid,
                        "cluster_name": r["cluster_name"],
                        "segment_ids": list(seg_ids or []),
                        "segment_count": int(r["segment_count"]),
                        "total_road_length_meters": float(r["total_road_length_meters"]),
                        "connectivity_score": r["connectivity_score"],
                        "cluster_status": r["cluster_status"],
                        "color": cluster_color_from_id(cid),
                        "verification_label": VERIFICATION_DISCLAIMER,
                        "verified_segment_count": 0,
                    },
                }
            )
        return {"type": "FeatureCollection", "name": "sitabuldi_parking_clusters", "features": features}

    def get_segments_geojson(self) -> dict[str, Any]:
        sql = text(
            """
            SELECT segment_id, properties, ST_AsGeoJSON(geom) AS geom_json
            FROM road_segments
            ORDER BY segment_id
            """
        )
        with self.db.session_scope() as session:
            rows = session.execute(sql).mappings().all()
        features: list[dict[str, Any]] = []
        for r in rows:
            props = r["properties"]
            if isinstance(props, str):
                props = json.loads(props)
            features.append(
                {
                    "type": "Feature",
                    "geometry": json.loads(r["geom_json"]),
                    "properties": dict(props or {}),
                }
            )
        return {"type": "FeatureCollection", "name": "sitabuldi_suitability", "features": features}
