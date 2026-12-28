from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Mapping, Sequence

SENSOR_TYPES: tuple[str, ...] = ("temperature", "humidity", "voltage", "pressure")
DEFAULT_LOCATIONS: tuple[str, ...] = (
    "plant-north",
    "plant-south",
    "warehouse-east",
    "datacenter-west",
)
ALL_LOCATIONS_LABEL = "All"

METRIC_META: dict[str, dict[str, str]] = {
    "temperature": {"label": "Temperature", "unit": "°C", "color": "#e05a47"},
    "humidity": {"label": "Humidity", "unit": "%", "color": "#2b8cbe"},
    "voltage": {"label": "Voltage", "unit": "V", "color": "#d99b26"},
    "pressure": {"label": "Pressure", "unit": "Pa", "color": "#2ca25f"},
}

SELECT_METRICS_1S_CQL = """
SELECT type, bucket_ts, location, reading_sum, reading_count, reading_min, reading_max
FROM sensor_metrics_1s
WHERE type = ? AND hour_bucket = ? AND bucket_ts >= ? AND bucket_ts <= ?
"""


@dataclass(frozen=True, slots=True)
class TimePoint:
    bucket_ts: datetime
    avg: float
    min: float
    max: float
    count: int


@dataclass(frozen=True, slots=True)
class TypeKPI:
    avg: float | None
    min: float | None
    max: float | None
    count: int
    latest_avg: float | None


@dataclass(frozen=True, slots=True)
class DashboardSnapshot:
    available_locations: list[str]
    total_readings: int
    ingestion_rate_per_sec: float
    seconds_since_last_bucket: float | None
    per_type_kpis: dict[str, TypeKPI]
    timeseries_by_type: dict[str, list[TimePoint]]


def ensure_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def compute_hour_buckets(start_utc: datetime, end_utc: datetime) -> list[datetime]:
    start = ensure_utc(start_utc).replace(minute=0, second=0, microsecond=0)
    end = ensure_utc(end_utc).replace(minute=0, second=0, microsecond=0)
    buckets: list[datetime] = []
    current = start
    while current <= end:
        buckets.append(current)
        current += timedelta(hours=1)
    return buckets


def _row_value(row: Any, field: str) -> Any:
    if isinstance(row, Mapping):
        return row[field]
    return getattr(row, field)


def fetch_window_rows(
    session: Any,
    prepared_stmt: Any,
    sensor_types: Sequence[str] = SENSOR_TYPES,
    window_minutes: int = 5,
    now_utc: datetime | None = None,
) -> list[dict[str, Any]]:
    end_utc = datetime.now(timezone.utc) if now_utc is None else ensure_utc(now_utc)
    start_utc = end_utc - timedelta(minutes=window_minutes)
    hour_buckets = compute_hour_buckets(start_utc, end_utc)

    results: list[dict[str, Any]] = []
    for sensor_type in sensor_types:
        for hour_bucket in hour_buckets:
            rows = session.execute(
                prepared_stmt,
                [sensor_type, hour_bucket, start_utc, end_utc],
            )
            for row in rows:
                results.append(
                    {
                        "type": str(_row_value(row, "type")),
                        "bucket_ts": ensure_utc(_row_value(row, "bucket_ts")),
                        "location": str(_row_value(row, "location")),
                        "reading_sum": float(_row_value(row, "reading_sum")),
                        "reading_count": int(_row_value(row, "reading_count")),
                        "reading_min": float(_row_value(row, "reading_min")),
                        "reading_max": float(_row_value(row, "reading_max")),
                    }
                )
    return results


def aggregate_metrics(
    rows: Sequence[Mapping[str, Any]],
    selected_location: str | None = None,
    window_seconds: int = 300,
    now_utc: datetime | None = None,
) -> DashboardSnapshot:
    ref_now = datetime.now(timezone.utc) if now_utc is None else ensure_utc(now_utc)
    locations = set(DEFAULT_LOCATIONS)
    for row in rows:
        loc = row.get("location")
        if loc:
            locations.add(str(loc))
    available_locations = sorted(locations)

    filter_location = (
        selected_location
        if selected_location and selected_location != ALL_LOCATIONS_LABEL
        else None
    )

    bucket_aggs: dict[tuple[str, datetime], list[float | int]] = {}
    type_totals: dict[str, list[float | int | None]] = {
        stype: [0.0, 0, None, None] for stype in SENSOR_TYPES
    }
    oldest_ts: datetime | None = None
    newest_ts: datetime | None = None
    total_readings = 0

    for row in rows:
        count = int(row["reading_count"])
        if count <= 0:
            continue
        loc = str(row.get("location", ""))
        if filter_location is not None and loc != filter_location:
            continue

        stype = str(row["type"])
        bucket_ts = ensure_utc(row["bucket_ts"])
        r_sum = float(row["reading_sum"])
        r_min = float(row["reading_min"])
        r_max = float(row["reading_max"])

        key = (stype, bucket_ts)
        agg = bucket_aggs.get(key)
        if agg is None:
            bucket_aggs[key] = [r_sum, count, r_min, r_max]
        else:
            agg[0] = float(agg[0]) + r_sum
            agg[1] = int(agg[1]) + count
            if r_min < float(agg[2]):
                agg[2] = r_min
            if r_max > float(agg[3]):
                agg[3] = r_max

        if stype not in type_totals:
            type_totals[stype] = [0.0, 0, None, None]
        totals = type_totals[stype]
        totals[0] = float(totals[0]) + r_sum
        totals[1] = int(totals[1]) + count
        totals[2] = r_min if totals[2] is None else min(float(totals[2]), r_min)
        totals[3] = r_max if totals[3] is None else max(float(totals[3]), r_max)

        total_readings += count
        if oldest_ts is None or bucket_ts < oldest_ts:
            oldest_ts = bucket_ts
        if newest_ts is None or bucket_ts > newest_ts:
            newest_ts = bucket_ts

    timeseries_by_type: dict[str, list[TimePoint]] = {stype: [] for stype in SENSOR_TYPES}
    for (stype, bucket_ts), (r_sum, count, r_min, r_max) in sorted(
        bucket_aggs.items(), key=lambda item: item[0][1]
    ):
        timeseries_by_type.setdefault(stype, []).append(
            TimePoint(
                bucket_ts=bucket_ts,
                avg=float(r_sum) / int(count),
                min=float(r_min),
                max=float(r_max),
                count=int(count),
            )
        )

    per_type_kpis: dict[str, TypeKPI] = {}
    for stype in SENSOR_TYPES:
        r_sum, count, r_min, r_max = type_totals[stype]
        series = timeseries_by_type.get(stype, [])
        if int(count) > 0:
            per_type_kpis[stype] = TypeKPI(
                avg=float(r_sum) / int(count),
                min=float(r_min) if r_min is not None else None,
                max=float(r_max) if r_max is not None else None,
                count=int(count),
                latest_avg=series[-1].avg if series else None,
            )
        else:
            per_type_kpis[stype] = TypeKPI(
                avg=None,
                min=None,
                max=None,
                count=0,
                latest_avg=None,
            )

    if total_readings > 0 and oldest_ts is not None and newest_ts is not None:
        elapsed_span = min(
            float(window_seconds),
            max(1.0, (ref_now - oldest_ts).total_seconds()),
        )
        ingestion_rate = total_readings / elapsed_span
        freshness = max(0.0, (ref_now - newest_ts).total_seconds())
    else:
        ingestion_rate = 0.0
        freshness = None

    return DashboardSnapshot(
        available_locations=available_locations,
        total_readings=total_readings,
        ingestion_rate_per_sec=ingestion_rate,
        seconds_since_last_bucket=freshness,
        per_type_kpis=per_type_kpis,
        timeseries_by_type=timeseries_by_type,
    )
