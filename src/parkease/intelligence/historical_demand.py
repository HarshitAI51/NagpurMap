"""Historical occupancy demand model used strictly as a Bayesian prior."""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING

from parkease.config import PROCESSED_DATA_DIR
from parkease.intelligence.models import HistoricalDemandPrior, HistoricalPatternRecord

if TYPE_CHECKING:
    from parkease.db.repositories import HistoricalDemandRepository


class HistoricalDemandModel:
    """Computes time-contextual Beta priors from historical occupancy records."""

    def __init__(
        self,
        history_path: Path = PROCESSED_DATA_DIR / "sitabuldi_historical_demand.json",
        max_prior_strength: float = 3.0,
        repository: HistoricalDemandRepository | None = None,
    ) -> None:
        self.history_path = Path(history_path)
        self.max_prior_strength = max_prior_strength
        self._repo = repository
        self._records: list[HistoricalPatternRecord] = []
        if self._repo is None:
            self._load()

    def _load(self) -> None:
        if not self.history_path.exists():
            return
        raw = json.loads(self.history_path.read_text(encoding="utf-8"))
        self._records = [HistoricalPatternRecord(**r) for r in raw.get("records", [])]

    def _save(self) -> None:
        self.history_path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "count": len(self._records),
            "records": [r.model_dump(mode="json") for r in self._records],
        }
        self.history_path.write_text(
            json.dumps(payload, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )

    @property
    def record_count(self) -> int:
        if self._repo is not None:
            return self._repo.count()
        return len(self._records)

    def add_record(self, record: HistoricalPatternRecord, persist: bool = True) -> None:
        if self._repo is not None:
            if persist:
                self._repo.add_record(record)
            else:
                self._records.append(record)
            return
        self._records.append(record)
        if persist:
            self._save()

    def add_observation(
        self,
        segment_id: str,
        timestamp: datetime,
        occupied_count: int,
        verified_capacity: int,
        special_event: str | None = None,
        persist: bool = True,
    ) -> HistoricalPatternRecord:
        dow = timestamp.weekday()
        rec = HistoricalPatternRecord(
            segment_id=segment_id,
            hour_of_day=timestamp.hour,
            day_of_week=dow,
            is_weekend=dow >= 5,
            special_event=special_event,
            occupied_count=min(max(0, occupied_count), verified_capacity),
            verified_capacity=verified_capacity,
            recorded_at=timestamp,
        )
        self.add_record(rec, persist=persist)
        return rec

    def get_prior(
        self,
        segment_id: str,
        target_time: datetime,
        special_event: str | None = None,
    ) -> HistoricalDemandPrior:
        """Return a Beta(alpha_prior, beta_prior) prior for the given time context."""
        hour = target_time.hour
        dow = target_time.weekday()
        is_weekend = dow >= 5

        seg_records = (
            self._repo.get_records_for_segment(segment_id)
            if self._repo is not None
            else [r for r in self._records if r.segment_id == segment_id]
        )
        if not seg_records:
            return HistoricalDemandPrior(
                segment_id=segment_id,
                hour_of_day=hour,
                day_of_week=dow,
                is_weekend=is_weekend,
                special_event=special_event,
                status="insufficient_history",
                mean_occupancy_rate=None,
                sample_count=0,
                alpha_prior=1.0,
                beta_prior=1.0,
                match_level="none",
            )

        # Hierarchical matching: exact (hour + dow + event) -> (hour + weekend + event) -> (hour)
        matched: list[HistoricalPatternRecord] = []
        match_level = "none"

        if special_event:
            exact_ev = [
                r
                for r in seg_records
                if r.hour_of_day == hour
                and r.day_of_week == dow
                and r.special_event == special_event
            ]
            if exact_ev:
                matched = exact_ev
                match_level = "hour_dow_event"

        if not matched:
            exact_dow = [
                r
                for r in seg_records
                if r.hour_of_day == hour
                and r.day_of_week == dow
                and (special_event is None or r.special_event == special_event)
            ]
            if exact_dow:
                matched = exact_dow
                match_level = "hour_dow"

        if not matched:
            weekend_match = [
                r
                for r in seg_records
                if r.hour_of_day == hour and r.is_weekend == is_weekend
            ]
            if weekend_match:
                matched = weekend_match
                match_level = "hour_weekend"

        if not matched:
            hour_match = [r for r in seg_records if r.hour_of_day == hour]
            if hour_match:
                matched = hour_match
                match_level = "hour_only"

        if not matched:
            return HistoricalDemandPrior(
                segment_id=segment_id,
                hour_of_day=hour,
                day_of_week=dow,
                is_weekend=is_weekend,
                special_event=special_event,
                status="insufficient_history",
                mean_occupancy_rate=None,
                sample_count=0,
                alpha_prior=1.0,
                beta_prior=1.0,
                match_level="none",
            )

        rates = [r.occupied_count / r.verified_capacity for r in matched]
        mean_rate = round(sum(rates) / len(rates), 4)
        # Keep prior strength bounded so fresh observations always outweigh historical priors
        pseudo_n = min(self.max_prior_strength, float(len(matched)))
        alpha_prior = round(1.0 + pseudo_n * mean_rate, 4)
        beta_prior = round(1.0 + pseudo_n * (1.0 - mean_rate), 4)

        return HistoricalDemandPrior(
            segment_id=segment_id,
            hour_of_day=hour,
            day_of_week=dow,
            is_weekend=is_weekend,
            special_event=special_event,
            status="available",
            mean_occupancy_rate=mean_rate,
            sample_count=len(matched),
            alpha_prior=alpha_prior,
            beta_prior=beta_prior,
            match_level=match_level,
        )
