# ParkEase — Intelligent Side-Lane Parking Discovery & Clustering System

A geospatial platform that discovers, analyses, segments, and clusters potentially suitable roadside parking areas in local streets and side lanes, starting with the pilot area **Sitabuldi, Nagpur, Maharashtra, India**.

## Phase 1: OpenStreetMap Road Data Extraction

Phase 1 sets up the Python project, connects to the Overpass API with caching and rate-limit/timeout handling, and extracts a clean GeoJSON road dataset for Sitabuldi (keeping `service` roads separate for manual review and excluding motorways, major highways, and pedestrian-only ways).

### Setup

```powershell
python -m venv .venv
.\.venv\Scripts\activate
pip install -r requirements.txt
pip install -e .
```

### Run Extraction

```powershell
# Default pilot: Sitabuldi, Nagpur
python scripts/extract_locality.py

# Custom locality or bounding box
python scripts/extract_locality.py --locality "Dharampeth, Nagpur, India"
python scripts/extract_locality.py --bbox 21.135 79.075 21.150 79.092 --name sitabuldi_custom
```

### Run Tests

```powershell
pytest -v
```
