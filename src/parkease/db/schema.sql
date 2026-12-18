-- ParkEase Phase 10: PostgreSQL + PostGIS Schema
-- Stores WGS84 geometries (SRID 4326) with GiST spatial indexes.
-- Metric calculations use ST_Transform(geom, 32644) (UTM Zone 44N).

CREATE EXTENSION IF NOT EXISTS postgis;

-- 1. Geographical Parking Clusters (Phase 3)
CREATE TABLE IF NOT EXISTS parking_clusters (
    cluster_id TEXT PRIMARY KEY,
    cluster_name TEXT NOT NULL,
    locality_slug TEXT NOT NULL DEFAULT 'sitabuldi_nagpur',
    segment_ids JSONB NOT NULL DEFAULT '[]'::jsonb,
    segment_count INTEGER NOT NULL CHECK (segment_count >= 0),
    total_road_length_meters DOUBLE PRECISION NOT NULL CHECK (total_road_length_meters >= 0),
    connectivity_score DOUBLE PRECISION,
    cluster_status TEXT NOT NULL DEFAULT 'unverified_candidate_cluster',
    metadata JSONB NOT NULL DEFAULT '{}'::jsonb,
    geom geometry(Polygon, 4326) NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_parking_clusters_geom ON parking_clusters USING GIST (geom);

-- 2. Road Segments & Baseline Suitability (Phases 2, 3, 5)
CREATE TABLE IF NOT EXISTS road_segments (
    segment_id TEXT PRIMARY KEY,
    osm_id BIGINT NOT NULL,
    cluster_id TEXT REFERENCES parking_clusters(cluster_id) ON DELETE SET NULL,
    cluster_name TEXT,
    road_name TEXT,
    highway TEXT NOT NULL,
    length_meters DOUBLE PRECISION NOT NULL CHECK (length_meters > 0),
    start_node TEXT NOT NULL,
    end_node TEXT NOT NULL,
    oneway TEXT NOT NULL DEFAULT 'no',
    start_node_degree INTEGER NOT NULL DEFAULT 1,
    end_node_degree INTEGER NOT NULL DEFAULT 1,
    assignment_status TEXT NOT NULL DEFAULT 'unassigned',
    suitability_score DOUBLE PRECISION NOT NULL DEFAULT 0.0,
    auto_suitability_status TEXT NOT NULL DEFAULT 'Needs more information',
    osm_tags JSONB NOT NULL DEFAULT '{}'::jsonb,
    missing_data_fields JSONB NOT NULL DEFAULT '[]'::jsonb,
    properties JSONB NOT NULL DEFAULT '{}'::jsonb,
    geom geometry(LineString, 4326) NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_road_segments_geom ON road_segments USING GIST (geom);
CREATE INDEX IF NOT EXISTS idx_road_segments_cluster ON road_segments (cluster_id);

-- 3. Administrator Field Verifications (Phase 5)
CREATE TABLE IF NOT EXISTS segment_verifications (
    segment_id TEXT PRIMARY KEY REFERENCES road_segments(segment_id) ON DELETE CASCADE,
    suitability_status TEXT NOT NULL,
    legal_parking_permission BOOLEAN NOT NULL DEFAULT FALSE,
    vehicle_types_permitted JSONB NOT NULL DEFAULT '[]'::jsonb,
    verified_capacity INTEGER CHECK (verified_capacity IS NULL OR verified_capacity >= 0),
    restrictions TEXT,
    verification_source TEXT NOT NULL,
    verification_date DATE NOT NULL,
    notes TEXT,
    evidence TEXT,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- 4. Driver Parking Sessions (Phase 6)
CREATE TABLE IF NOT EXISTS parking_sessions (
    session_id TEXT PRIMARY KEY,
    segment_id TEXT NOT NULL REFERENCES road_segments(segment_id) ON DELETE CASCADE,
    user_id TEXT NOT NULL,
    vehicle_type TEXT NOT NULL DEFAULT 'car',
    parked_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    departed_at TIMESTAMPTZ,
    session_status TEXT NOT NULL,
    confirmation_source TEXT NOT NULL,
    idempotency_key TEXT UNIQUE
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_active_session_user_segment
    ON parking_sessions (segment_id, user_id)
    WHERE session_status = 'active';
CREATE INDEX IF NOT EXISTS idx_parking_sessions_segment_status
    ON parking_sessions (segment_id, session_status);

-- 5. Partner & GPS Occupancy Observations (Phases 6 & 7)
CREATE TABLE IF NOT EXISTS occupancy_observations (
    observation_id TEXT PRIMARY KEY,
    segment_id TEXT NOT NULL REFERENCES road_segments(segment_id) ON DELETE CASCADE,
    source TEXT NOT NULL,
    observed_occupied INTEGER NOT NULL CHECK (observed_occupied >= 0),
    confidence DOUBLE PRECISION NOT NULL CHECK (confidence >= 0.0 AND confidence <= 1.0),
    observed_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    reporter_id TEXT NOT NULL,
    notes TEXT,
    idempotency_key TEXT UNIQUE
);
CREATE INDEX IF NOT EXISTS idx_occupancy_obs_segment_time
    ON occupancy_observations (segment_id, observed_at DESC);

-- 6. Append-Only Audit Trail (Phase 6)
CREATE TABLE IF NOT EXISTS audit_events (
    event_id TEXT PRIMARY KEY,
    segment_id TEXT NOT NULL,
    event_type TEXT NOT NULL,
    source TEXT NOT NULL,
    timestamp TIMESTAMPTZ NOT NULL DEFAULT now(),
    details JSONB NOT NULL DEFAULT '{}'::jsonb
);
CREATE INDEX IF NOT EXISTS idx_audit_events_segment_time
    ON audit_events (segment_id, timestamp DESC);

-- 7. Historical Demand Records (Phase 7)
CREATE TABLE IF NOT EXISTS historical_demand_records (
    id BIGSERIAL PRIMARY KEY,
    segment_id TEXT NOT NULL REFERENCES road_segments(segment_id) ON DELETE CASCADE,
    hour_of_day SMALLINT NOT NULL CHECK (hour_of_day BETWEEN 0 AND 23),
    day_of_week SMALLINT NOT NULL CHECK (day_of_week BETWEEN 0 AND 6),
    is_weekend BOOLEAN NOT NULL,
    special_event TEXT,
    occupied_count INTEGER NOT NULL CHECK (occupied_count >= 0),
    verified_capacity INTEGER NOT NULL CHECK (verified_capacity > 0),
    recorded_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_historical_demand_lookup
    ON historical_demand_records (segment_id, hour_of_day, day_of_week);
