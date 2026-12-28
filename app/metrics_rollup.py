from __future__ import annotations

from dataclasses import dataclass
import time
from typing import Any, Mapping
from uuid import UUID


@dataclass(frozen=True, slots=True)
class RollupRecord:
    sensor_type: str
    hour_bucket_ms: int
    bucket_ts_ms: int
    location: str
    reading_sum: float
    reading_count: int
    reading_min: float
    reading_max: float


@dataclass(slots=True)
class _BucketState:
    reading_sum: float
    reading_count: int
    reading_min: float
    reading_max: float
    dirty: bool
    last_updated_monotonic: float


def parse_sensor_payload(payload: Mapping[str, Any]) -> tuple[UUID, int, str, str, float]:
    sensor_id = UUID(str(payload["sensor_id"]))
    reading_time_ms = int(payload["reading_time"])
    sensor_type = str(payload["type"])
    raw_location = payload.get("location")
    location = str(raw_location) if raw_location else "unknown"
    reading = float(payload["reading"])
    return sensor_id, reading_time_ms, sensor_type, location, reading


class MetricsRollupBuffer:
    def __init__(self, evict_after_sec: float = 10.0, max_buckets: int = 1000) -> None:
        self._evict_after_sec = evict_after_sec
        self._max_buckets = max_buckets
        self._buckets: dict[tuple[str, str, int], _BucketState] = {}

    def __len__(self) -> int:
        return len(self._buckets)

    def add(
        self,
        sensor_type: str,
        location: str,
        reading_time_ms: int,
        reading: float,
        now_monotonic: float | None = None,
    ) -> None:
        now = time.monotonic() if now_monotonic is None else now_monotonic
        bucket_ts_ms = (reading_time_ms // 1_000) * 1_000
        key = (sensor_type, location, bucket_ts_ms)
        state = self._buckets.get(key)
        if state is None:
            self._buckets[key] = _BucketState(
                reading_sum=reading,
                reading_count=1,
                reading_min=reading,
                reading_max=reading,
                dirty=True,
                last_updated_monotonic=now,
            )
            return

        state.reading_sum += reading
        state.reading_count += 1
        if reading < state.reading_min:
            state.reading_min = reading
        if reading > state.reading_max:
            state.reading_max = reading
        state.dirty = True
        state.last_updated_monotonic = now

    def drain_dirty(
        self,
        now_monotonic: float | None = None,
        force_all: bool = False,
    ) -> list[RollupRecord]:
        now = time.monotonic() if now_monotonic is None else now_monotonic
        records: list[RollupRecord] = []

        for (sensor_type, location, bucket_ts_ms), state in self._buckets.items():
            if not state.dirty:
                continue
            hour_bucket_ms = (bucket_ts_ms // 3_600_000) * 3_600_000
            records.append(
                RollupRecord(
                    sensor_type=sensor_type,
                    hour_bucket_ms=hour_bucket_ms,
                    bucket_ts_ms=bucket_ts_ms,
                    location=location,
                    reading_sum=state.reading_sum,
                    reading_count=state.reading_count,
                    reading_min=state.reading_min,
                    reading_max=state.reading_max,
                )
            )
            state.dirty = False

        if force_all:
            self._buckets.clear()
            return records

        expired_keys = [
            key
            for key, state in self._buckets.items()
            if not state.dirty and (now - state.last_updated_monotonic) >= self._evict_after_sec
        ]
        for key in expired_keys:
            del self._buckets[key]

        if len(self._buckets) > self._max_buckets:
            clean_keys = sorted(
                (
                    (state.last_updated_monotonic, key)
                    for key, state in self._buckets.items()
                    if not state.dirty
                ),
                key=lambda item: item[0],
            )
            excess = len(self._buckets) - self._max_buckets
            for _, key in clean_keys[:excess]:
                del self._buckets[key]

        return records
