"""CLI entrypoint for Phase 5: Roadside Parking Suitability Assessment."""

from __future__ import annotations

from parkease.suitability import SuitabilityAssessor


def main() -> None:
    assessor = SuitabilityAssessor()
    result = assessor.assess_from_files()
    s = result.report["summary"]
    print("Phase 5 Suitability Assessment complete:")
    print(f"  Total segments        : {s['total_segments']}")
    print(f"  Mean suitability score: {s['mean_suitability_score']} / 100")
    print(f"  Status counts         : {s['status_counts']}")
    print(f"  Map state counts      : {s['map_state_counts']}")
    print(f"  GeoJSON               : {result.suitability_geojson_path}")
    print(f"  Report (MD)           : {result.report_md_path}")


if __name__ == "__main__":
    main()
