"""Overpass API & Nominatim client with local caching, retries, and rate-limit handling."""

from __future__ import annotations

import hashlib
import json
import logging
import re
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import requests

from parkease.config import (
    BoundingBox,
    DEFAULT_USER_AGENT,
    NOMINATIM_SEARCH_URL,
    OVERPASS_ENDPOINTS,
    RAW_DATA_DIR,
)

logger = logging.getLogger(__name__)

RETRYABLE_STATUS_CODES = {429, 502, 503, 504}


class OverpassClientError(RuntimeError):
    """Raised when Overpass or Nominatim requests fail after retries."""


def _slugify(value: str) -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9]+", "_", value.strip().lower()).strip("_")
    return cleaned or "locality"


class OverpassClient:
    """Resilient client for Overpass API queries with file-based caching."""

    def __init__(
        self,
        cache_dir: Path = RAW_DATA_DIR,
        endpoints: tuple[str, ...] = OVERPASS_ENDPOINTS,
        timeout_seconds: int = 60,
        max_retries: int = 3,
        backoff_base_seconds: float = 2.0,
        user_agent: str = DEFAULT_USER_AGENT,
        session: requests.Session | None = None,
    ) -> None:
        self.cache_dir = Path(cache_dir)
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.endpoints = endpoints
        self.timeout_seconds = timeout_seconds
        self.max_retries = max_retries
        self.backoff_base_seconds = backoff_base_seconds
        self.user_agent = user_agent
        self.session = session or requests.Session()
        self.session.headers.update({"User-Agent": self.user_agent})

    @staticmethod
    def build_highway_query(bbox: BoundingBox, timeout: int = 60) -> str:
        """Build an Overpass QL query fetching all highway ways and their nodes."""
        bounds = bbox.to_overpass_str()
        return (
            f"[out:json][timeout:{timeout}];\n"
            "(\n"
            f'  way["highway"]({bounds});\n'
            ");\n"
            "out body;\n"
            ">;\n"
            "out skel qt;"
        )

    def resolve_locality_bbox(
        self,
        locality_name: str,
        force_refresh: bool = False,
    ) -> tuple[BoundingBox, dict[str, Any]]:
        """Resolve a locality name to a WGS84 bounding box via Nominatim (with cache)."""
        slug = _slugify(locality_name)
        cache_path = self.cache_dir / f"nominatim_{slug}.json"

        if cache_path.exists() and not force_refresh:
            cached = json.loads(cache_path.read_text(encoding="utf-8"))
            bbox = BoundingBox(**cached["bbox"])
            return bbox, {
                "cache_hit": True,
                "cache_path": str(cache_path),
                "display_name": cached.get("display_name", locality_name),
            }

        params = {
            "q": locality_name,
            "format": "json",
            "limit": 1,
        }
        last_error: Exception | None = None
        for attempt in range(1, self.max_retries + 1):
            try:
                resp = self.session.get(
                    NOMINATIM_SEARCH_URL,
                    params=params,
                    timeout=self.timeout_seconds,
                )
                if resp.status_code in RETRYABLE_STATUS_CODES:
                    raise requests.HTTPError(
                        f"Nominatim HTTP {resp.status_code}", response=resp
                    )
                resp.raise_for_status()
                results = resp.json()
                if not results:
                    raise OverpassClientError(
                        f"No geocoding results found for locality: {locality_name!r}"
                    )
                top = results[0]
                south, north, west, east = (float(x) for x in top["boundingbox"])
                bbox = BoundingBox(south=south, west=west, north=north, east=east)
                payload = {
                    "query": locality_name,
                    "display_name": top.get("display_name", locality_name),
                    "osm_type": top.get("osm_type"),
                    "osm_id": top.get("osm_id"),
                    "bbox": bbox.model_dump(),
                    "fetched_at": datetime.now(timezone.utc).isoformat(),
                }
                cache_path.write_text(
                    json.dumps(payload, indent=2, ensure_ascii=False),
                    encoding="utf-8",
                )
                return bbox, {
                    "cache_hit": False,
                    "cache_path": str(cache_path),
                    "display_name": payload["display_name"],
                }
            except (requests.RequestException, ValueError) as exc:
                last_error = exc
                if attempt < self.max_retries:
                    delay = self.backoff_base_seconds ** attempt
                    logger.warning(
                        "Nominatim attempt %d/%d failed (%s); retrying in %.1fs",
                        attempt,
                        self.max_retries,
                        exc,
                        delay,
                    )
                    time.sleep(delay)

        raise OverpassClientError(
            f"Failed to geocode locality {locality_name!r}: {last_error}"
        ) from last_error

    def fetch_roads(
        self,
        bbox: BoundingBox,
        cache_name: str,
        force_refresh: bool = False,
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        """Fetch raw Overpass highway data for a bounding box, using local cache if available."""
        query = self.build_highway_query(bbox=bbox, timeout=self.timeout_seconds)
        query_hash = hashlib.sha256(query.encode("utf-8")).hexdigest()[:12]
        cache_path = self.cache_dir / f"{_slugify(cache_name)}_{query_hash}.json"

        if cache_path.exists() and not force_refresh:
            logger.info("Using cached Overpass response: %s", cache_path)
            data = json.loads(cache_path.read_text(encoding="utf-8"))
            return data, {
                "cache_hit": True,
                "cache_path": str(cache_path),
                "endpoint_used": None,
                "query_hash": query_hash,
                "fetched_at": data.get("_parkease_meta", {}).get("fetched_at"),
            }

        last_error: Exception | None = None
        for endpoint in self.endpoints:
            for attempt in range(1, self.max_retries + 1):
                try:
                    logger.info(
                        "Querying Overpass endpoint %s (attempt %d/%d)",
                        endpoint,
                        attempt,
                        self.max_retries,
                    )
                    resp = self.session.post(
                        endpoint,
                        data={"data": query},
                        timeout=self.timeout_seconds + 10,
                    )
                    if resp.status_code in RETRYABLE_STATUS_CODES:
                        retry_after = resp.headers.get("Retry-After")
                        wait_s = (
                            float(retry_after)
                            if retry_after and retry_after.isdigit()
                            else self.backoff_base_seconds ** attempt
                        )
                        logger.warning(
                            "Overpass rate-limited/unavailable (%s) at %s; waiting %.1fs",
                            resp.status_code,
                            endpoint,
                            wait_s,
                        )
                        if attempt < self.max_retries:
                            time.sleep(wait_s)
                            continue
                        resp.raise_for_status()

                    resp.raise_for_status()
                    data = resp.json()
                    if "elements" not in data:
                        raise OverpassClientError(
                            f"Unexpected Overpass payload from {endpoint}: missing 'elements'"
                        )

                    fetched_at = datetime.now(timezone.utc).isoformat()
                    data["_parkease_meta"] = {
                        "fetched_at": fetched_at,
                        "endpoint": endpoint,
                        "query_hash": query_hash,
                        "bbox": bbox.model_dump(),
                    }
                    cache_path.write_text(
                        json.dumps(data, ensure_ascii=False),
                        encoding="utf-8",
                    )
                    return data, {
                        "cache_hit": False,
                        "cache_path": str(cache_path),
                        "endpoint_used": endpoint,
                        "query_hash": query_hash,
                        "fetched_at": fetched_at,
                    }
                except (requests.RequestException, ValueError, OverpassClientError) as exc:
                    last_error = exc
                    if attempt < self.max_retries:
                        delay = self.backoff_base_seconds ** attempt
                        logger.warning(
                            "Overpass request failed on %s (%s); retrying in %.1fs",
                            endpoint,
                            exc,
                            delay,
                        )
                        time.sleep(delay)

        raise OverpassClientError(
            f"All Overpass endpoints failed for bbox {bbox.to_overpass_str()}: {last_error}"
        ) from last_error
