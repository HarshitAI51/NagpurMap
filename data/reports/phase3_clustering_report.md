# ParkEase Phase 3 Geographical Parking Clustering Report

## Summary Metrics
- **Total Clusters Generated**: 30
- **Total Candidate Segments**: 282
- **Assigned Segments**: 275
- **Unassigned Segments**: 7
- **Largest Cluster (segments / length)**: 18 segments (1695.47 m)
- **Smallest Cluster (segments / length)**: 2 segments (15.96 m)
- **Mean Segments per Cluster**: 9.17

## Connectivity Analysis (Phase 2 -> Phase 3)
- **Phase 2 Candidate-Only Weakly Connected Components**: 30
- **Full-Network Components Touching Candidate Nodes**: 3
- **Components Bridged via Excluded Major/Service Roads**: 27
- **Candidate Dead-End Nodes**: 141
- **Connected to Major/Service Road**: 96
- **Terminating at Extraction Boundary**: 8
- **Genuine Dead-Ends (Cul-de-Sacs)**: 37

## Algorithm & Parameters
- **Algorithm**: `network_constrained_region_growing`
- **Max Cluster Radius (m)**: 220.0
- **Max Segments per Cluster**: 18
- **Min Segments per Cluster**: 2
- **Max Connector Bridge Distance (m)**: 120.0
- **Max Cluster Road Length (m)**: 1800.0

## Cluster Breakdown
| Cluster ID | Cluster Name | Segments | Total Length (m) | Connectivity Score | Status |
| --- | --- | ---: | ---: | ---: | --- |
| `clu_sitabuldi_ec98bcc6` | Local Lane Cluster EC98BCC6 | 18 | 648.95 | 1.0 | `unverified_candidate_cluster` |
| `clu_sitabuldi_b2868480` | Local Lane Cluster B2868480 | 18 | 1695.47 | 1.0 | `unverified_candidate_cluster` |
| `clu_sitabuldi_62c69fc0` | Dadasaheb Karnewar Road Cluster | 18 | 806.15 | 1.0 | `unverified_candidate_cluster` |
| `clu_sitabuldi_34cac4e8` | Local Lane Cluster 34CAC4E8 | 18 | 894.37 | 1.0 | `unverified_candidate_cluster` |
| `clu_sitabuldi_bbf964df` | Local Lane Cluster BBF964DF | 8 | 730.62 | 1.0 | `unverified_candidate_cluster` |
| `clu_sitabuldi_11b114fa` | Local Lane Cluster 11B114FA | 18 | 1050.91 | 1.0 | `unverified_candidate_cluster` |
| `clu_sitabuldi_17ff5878` | Dadasaheb Karnewar Road Cluster | 18 | 1152.11 | 1.0 | `unverified_candidate_cluster` |
| `clu_sitabuldi_ae0cda46` | Pakodewala Gali Cluster | 13 | 776.43 | 1.0 | `unverified_candidate_cluster` |
| `clu_sitabuldi_7511ef66` | Local Lane Cluster 7511EF66 | 14 | 800.15 | 1.0 | `unverified_candidate_cluster` |
| `clu_sitabuldi_f3666e86` | Modi Number 1 Cluster | 8 | 1306.04 | 1.0 | `unverified_candidate_cluster` |
| `clu_sitabuldi_ab22edfc` | Local Lane Cluster AB22EDFC | 18 | 1204.53 | 1.0 | `unverified_candidate_cluster` |
| `clu_sitabuldi_30ae4193` | Local Lane Cluster 30AE4193 | 18 | 1160.19 | 1.0 | `unverified_candidate_cluster` |
| `clu_sitabuldi_4071ed25` | Local Lane Cluster 4071ED25 | 17 | 1573.86 | 1.0 | `unverified_candidate_cluster` |
| `clu_sitabuldi_b40c220e` | Local Lane Cluster B40C220E | 5 | 602.19 | 1.0 | `unverified_candidate_cluster` |
| `clu_sitabuldi_9d436dd4` | Local Lane Cluster 9D436DD4 | 6 | 442.5 | 1.0 | `unverified_candidate_cluster` |
| `clu_sitabuldi_e093adb9` | Local Lane Cluster E093ADB9 | 9 | 865.97 | 1.0 | `unverified_candidate_cluster` |
| `clu_sitabuldi_b86d4ebf` | Local Lane Cluster B86D4EBF | 3 | 341.07 | 0.9 | `unverified_candidate_cluster` |
| `clu_sitabuldi_08ba03d5` | Local Lane Cluster 08BA03D5 | 3 | 1681.97 | 0.467 | `unverified_candidate_cluster` |
| `clu_sitabuldi_6401e860` | Local Lane Cluster 6401E860 | 6 | 1088.17 | 1.0 | `unverified_candidate_cluster` |
| `clu_sitabuldi_f2067f4a` | Local Lane Cluster F2067F4A | 4 | 547.24 | 1.0 | `unverified_candidate_cluster` |
| `clu_sitabuldi_765f079f` | Local Lane Cluster 765F079F | 3 | 370.03 | 1.0 | `unverified_candidate_cluster` |
| `clu_sitabuldi_802cedb4` | dattaji didodkar marg Cluster | 7 | 641.33 | 1.0 | `unverified_candidate_cluster` |
| `clu_sitabuldi_e8aced8f` | Local Lane Cluster E8ACED8F | 2 | 1062.54 | 0.35 | `unverified_candidate_cluster` |
| `clu_sitabuldi_9c146136` | Local Lane Cluster 9C146136 | 5 | 394.33 | 1.0 | `unverified_candidate_cluster` |
| `clu_sitabuldi_ab6ba8f5` | Local Lane Cluster AB6BA8F5 | 5 | 821.39 | 0.94 | `unverified_candidate_cluster` |
| `clu_sitabuldi_dbf1b0a0` | Local Lane Cluster DBF1B0A0 | 4 | 425.49 | 1.0 | `unverified_candidate_cluster` |
| `clu_sitabuldi_90f10604` | Local Lane Cluster 90F10604 | 2 | 15.96 | 0.5 | `unverified_candidate_cluster` |
| `clu_sitabuldi_39a46637` | Local Lane Cluster 39A46637 | 2 | 233.76 | 0.35 | `unverified_candidate_cluster` |
| `clu_sitabuldi_e48f2a33` | Local Lane Cluster E48F2A33 | 3 | 238.44 | 1.0 | `unverified_candidate_cluster` |
| `clu_sitabuldi_bd0552f1` | Local Lane Cluster BD0552F1 | 2 | 411.91 | 0.35 | `unverified_candidate_cluster` |

## Known Limitations
- Clusters represent geographical discovery units of unverified candidate lanes, not legally permitted parking zones or real-time capacity.
- 7 candidate segments remain unassigned because they are isolated beyond the configured connector bridge distance or below min_segments_per_cluster.
- 8 road endpoints terminate at the Sitabuldi bounding-box boundary; connectivity outside the pilot bbox is not included.
