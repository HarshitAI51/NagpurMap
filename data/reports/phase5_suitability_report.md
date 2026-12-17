# ParkEase Phase 5 Roadside Parking Suitability Report

> **Important**: OpenStreetMap data alone cannot establish whether roadside parking is legally permitted. Segments marked `Candidate for field inspection` or `Needs more information` require physical verification.

## Summary Metrics
- **Total Segments Assessed**: 282
- **Total Clusters Covered**: 30
- **Mean Suitability Score**: 70.9 / 100
- **Legally Verified Segments**: 0
- **Candidate for Field Inspection**: 222
- **Needs More Information**: 17
- **Restricted**: 4
- **Rejected**: 39

## Map Visual States
| Color State | Segment Count | Meaning |
| --- | ---: | --- |
| Green (`#16a34a`) | 0 | Legally verified available parking (verified capacity > 0) |
| Yellow (`#eab308`) | 222 | Candidate awaiting field inspection |
| Red (`#dc2626`) | 43 | Restricted or Rejected |
| Grey (`#64748b`) | 17 | Insufficient information / Needs more information |

## Missing Data Documentation (Why OSM Alone Is Insufficient)
| Missing Attribute | Segments Missing | Share (%) |
| --- | ---: | ---: |
| `width` | 282 | 100.0% |
| `sidewalk_or_footpath` | 282 | 100.0% |
| `osm_parking_tags` | 282 | 100.0% |
| `building_entrances` | 282 | 100.0% |
| `emergency_access` | 282 | 100.0% |
| `lanes` | 278 | 98.6% |
| `access` | 278 | 98.6% |
| `surface` | 277 | 98.2% |
