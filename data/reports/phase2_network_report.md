# ParkEase Phase 2 Road Network Construction Report

## Build Metadata
- **Input Dataset**: `C:\Users\hp\Pictures\My Personal Projects\parking\data\processed\sitabuldi_nagpur_roads.geojson`
- **Geographic CRS**: `EPSG:4326`
- **Metric CRS**: `EPSG:32644`
- **Generated At (UTC)**: `2026-12-17T06:12:42.841866+00:00`

## Summary Metrics
- **Original Road Feature Count**: 153
- **Generated Segment Count**: 282
- **Total Segment Length**: 24.886 km
- **Graph Nodes**: 277
- **Graph Directed Edges**: 556
- **Weakly Connected Components**: 30
- **Strongly Connected Components**: 32
- **Invalid Geometries Skipped**: 0
- **Zero-Length Geometries Skipped**: 0
- **Duplicate Geometries Skipped**: 0

## Topology & Intersection Analysis
- **Genuine Intersection Nodes (degree >= 3 or multi-way junction)**: 123
- **Dead-End Nodes (undirected degree == 1)**: 141
- **One-Way Segments**: 8
- **Bidirectional Segments**: 274
- **Grade-Separated Shared Nodes Avoided**: 0
- **2D Visual Crossings Without Shared Node (Not Split)**: 0
- **Largest Weakly Connected Component (nodes / edges)**: 56 nodes (20.22%)
- **Isolated / Disconnected Components**: 29

## Identified Topology Limitations
- Candidate-only subgraph has 30 weakly connected components (largest holds 20.22% of nodes) because excluded collector/arterial roads (primary/secondary/tertiary) and unreviewed service roads bridge local pockets.
- 141 dead-end nodes exist; some are genuine cul-de-sacs while others terminate at excluded main roads or at the Sitabuldi bounding-box boundary.
