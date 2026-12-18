# ParkEase Phase 7 — Probabilistic Parking Intelligence Report

## 1. Pilot Eligibility Status
- **Sitabuldi Pilot Segments**: 282 total segments across 30 clusters.
- **Legally Verified Segments (`verified_capacity > 0`)**: **0**
- **Public Intelligence Estimates Active**: **False** (all 282 pilot segments remain ineligible until administrator field verification; no real Sitabuldi occupancy is fabricated).

## 2. Estimation Methodology (Beta-Binomial Bayesian Evidence Fusion)
Instead of summing arbitrary weights, `ProbabilisticOccupancyEstimator` models occupancy probabilistically over each verified segment's **unconfirmed** spaces:

1. **Confirmed vs. Estimated Occupancy Separation**:
   - Let $C$ be `verified_capacity` and $k_{\text{conf}} \in [0, C]$ be active driver-confirmed sessions from `OccupancyCoordinator`.
   - `confirmed_occupied_count` is strictly $k_{\text{conf}}$, leaving $N_{\text{rem}} = C - k_{\text{conf}}$ remaining unconfirmed spaces.
2. **Historical Demand Prior (`HistoricalDemandModel`)**:
   - Matches `(segment_id, hour_of_day, day_of_week, is_weekend, special_event)` hierarchically.
   - Acts strictly as a bounded Beta prior $\text{Beta}(\alpha_0, \beta_0)$ with `max_prior_strength = 3.0`. When no historical records exist, returns `status = "insufficient_history"` and an uninformative $\text{Beta}(1, 1)$ prior.
3. **Exponential Time Decay & Source Reliability**:
   - Each observation $i$ (attendant, authorized CCTV, shopkeeper, GPS zone evidence) is weighted by:
     $$w_i = r_i \cdot c_i \cdot \exp\left(-\frac{\ln 2 \cdot \Delta t_i}{\tau_{1/2}}\right) \cdot C$$
     with configurable `source_reliability` ($r_i$), `source_confidence` ($c_i$), and half-life $\tau_{1/2} = 20\text{ min}$.
   - Observations older than `stale_after_minutes` ($30\text{ min}$) are marked `stale`.
4. **Conflict Tempering & Capacity Clamping**:
   - When fresh observations spread by $\ge 2$ vehicles or contradict $k_{\text{conf}}$, `conflict_detected = True` is set, evidence weights are tempered by $0.5\times$ to widen posterior uncertainty, and `confidence_level` is penalized.
   - All reported counts are clamped to $[0, C]$.
5. **Exact Beta-Binomial Predictive Distribution**:
   - Over $N_{\text{rem}}$ unconfirmed spaces, the predictive PMF $P(U = u) = \text{BetaBinomial}(N_{\text{rem}}, \alpha, \beta)$ yields:
     - `expected_occupied_spaces` $= k_{\text{conf}} + E[U] \in [k_{\text{conf}}, C]$
     - `expected_available_spaces` $= C - E[O] = N_{\text{rem}} - E[U]$
     - `prob_at_least_1_available` $= P(A \ge 1)$ and `prob_at_least_2_available` $= P(A \ge 2)$, guaranteeing $0 \le P(A \ge 2) \le P(A \ge 1) \le 1$.

## 3. Assumptions & Limitations
- **Cluster-level independence assumption**: `estimate_cluster` aggregates segment probabilities assuming conditional independence across segments in a cluster; correlated spillover demand between adjacent lanes is not yet modeled.
- **Prior calibration**: Default `source_reliability` values (`attendant: 0.95`, `cctv_authorized: 0.90`, `shopkeeper: 0.75`, `gps_evidence: 0.65`) are configurable priors and must be empirically calibrated once field pilot observations are collected.
- **GPS congestion filtering**: GPS evidence rejects moving traffic (`speed_mps > 0.8` or `dwell_seconds < 45`) and does not claim individual slot-level detection.
- **No Google Maps traffic integration**: Excluded per Phase 7 scope.

## 4. Synthetic Test Results
All **35/35** tests in `pytest -v` pass (including **7 new tests** in `tests/test_intelligence.py`):
- Verified and zero-capacity eligibility enforcement (`eligible=False`, `None` estimates).
- Separation of driver-confirmed sessions (`confirmed_occupied_count`) from shopkeeper/attendant observations.
- Conflict detection widening uncertainty and reducing `confidence_level`.
- Exponential time-decay and `stale` marking on 90-minute-old observations.
- Duplicate driver session, duplicate partner observation, and duplicate GPS idempotency rejection + moving traffic filtering.
- Historical demand prior (`insufficient_history` fallback, hierarchical matching, fresh-evidence override, and calibrated `P(>=2) <= P(>=1)` invariants).
- End-to-end FastAPI verification of `/api/intelligence/segments/{id}/estimate`, `/api/intelligence/clusters/{id}/estimate`, and `/api/intelligence/summary` (confirming `eligible_segments == 0` on the real Sitabuldi pilot).
