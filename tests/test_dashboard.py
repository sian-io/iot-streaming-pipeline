from datetime import datetime, timezone
from types import SimpleNamespace
import unittest

from dashboard.metrics_service import (
    ALL_LOCATIONS_LABEL,
    SENSOR_TYPES,
    aggregate_metrics,
    compute_hour_buckets,
    fetch_window_rows,
)


class _FakeSession:
    def __init__(self, rows_by_call):
        self._rows_by_call = list(rows_by_call)
        self.calls = []

    def execute(self, stmt, params):
        self.calls.append((stmt, params))
        return self._rows_by_call.pop(0) if self._rows_by_call else []


class TestDashboardMetricsService(unittest.TestCase):
    def test_compute_hour_buckets_same_hour_and_crosses_hour_boundary(self):
        same = compute_hour_buckets(
            datetime(2026, 12, 27, 12, 10, 0, tzinfo=timezone.utc),
            datetime(2026, 12, 27, 12, 15, 0, tzinfo=timezone.utc),
        )
        self.assertEqual(same, [datetime(2026, 12, 27, 12, 0, 0, tzinfo=timezone.utc)])

        crossed = compute_hour_buckets(
            datetime(2026, 12, 27, 12, 57, 30, tzinfo=timezone.utc),
            datetime(2026, 12, 27, 13, 2, 30, tzinfo=timezone.utc),
        )
        self.assertEqual(
            crossed,
            [
                datetime(2026, 12, 27, 12, 0, 0, tzinfo=timezone.utc),
                datetime(2026, 12, 27, 13, 0, 0, tzinfo=timezone.utc),
            ],
        )

    def test_fetch_window_rows_queries_every_type_and_hour_bucket_and_normalizes_utc(self):
        now_utc = datetime(2026, 12, 27, 13, 2, 0, tzinfo=timezone.utc)
        naive_ts = datetime(2026, 12, 27, 13, 1, 55)
        fake_row = SimpleNamespace(
            type="temperature",
            bucket_ts=naive_ts,
            location="plant-north",
            reading_sum=340.0,
            reading_count=10,
            reading_min=32.0,
            reading_max=36.0,
        )
        session = _FakeSession([[fake_row]])
        rows = fetch_window_rows(
            session,
            "STMT",
            sensor_types=("temperature",),
            window_minutes=5,
            now_utc=now_utc,
        )
        self.assertEqual(len(session.calls), 2)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["bucket_ts"].tzinfo, timezone.utc)

    def test_aggregate_metrics_computes_exact_weighted_average_across_consumers(self):
        now_utc = datetime(2026, 12, 27, 13, 5, 10, tzinfo=timezone.utc)
        ts = datetime(2026, 12, 27, 13, 5, 0)
        rows = [
            {
                "type": "temperature",
                "bucket_ts": ts,
                "location": "plant-north",
                "reading_sum": 300.0,
                "reading_count": 10,
                "reading_min": 28.0,
                "reading_max": 32.0,
            },
            {
                "type": "temperature",
                "bucket_ts": ts,
                "location": "plant-north",
                "reading_sum": 1200.0,
                "reading_count": 30,
                "reading_min": 38.0,
                "reading_max": 42.0,
            },
            {
                "type": "temperature",
                "bucket_ts": ts,
                "location": "datacenter-west",
                "reading_sum": 200.0,
                "reading_count": 10,
                "reading_min": 19.0,
                "reading_max": 21.0,
            },
        ]
        snap_all = aggregate_metrics(
            rows,
            selected_location=ALL_LOCATIONS_LABEL,
            window_seconds=300,
            now_utc=now_utc,
        )
        self.assertAlmostEqual(snap_all.per_type_kpis["temperature"].avg, 34.0)
        self.assertAlmostEqual(snap_all.per_type_kpis["temperature"].min, 19.0)
        self.assertAlmostEqual(snap_all.per_type_kpis["temperature"].max, 42.0)
        self.assertEqual(snap_all.total_readings, 50)
        self.assertAlmostEqual(snap_all.ingestion_rate_per_sec, 50.0 / 10.0)
        self.assertAlmostEqual(snap_all.seconds_since_last_bucket, 10.0)

        snap_north = aggregate_metrics(
            rows,
            selected_location="plant-north",
            window_seconds=300,
            now_utc=now_utc,
        )
        self.assertAlmostEqual(snap_north.per_type_kpis["temperature"].avg, 37.5)
        self.assertEqual(snap_north.total_readings, 40)

    def test_aggregate_metrics_handles_empty_rows_and_unmatched_location(self):
        now_utc = datetime(2026, 12, 27, 13, 5, 10, tzinfo=timezone.utc)
        empty = aggregate_metrics(
            [],
            selected_location=None,
            window_seconds=300,
            now_utc=now_utc,
        )
        self.assertEqual(empty.total_readings, 0)
        self.assertEqual(empty.ingestion_rate_per_sec, 0.0)
        self.assertIsNone(empty.seconds_since_last_bucket)
        for stype in SENSOR_TYPES:
            self.assertIsNone(empty.per_type_kpis[stype].avg)
            self.assertEqual(empty.timeseries_by_type[stype], [])

        rows = [
            {
                "type": "voltage",
                "bucket_ts": now_utc,
                "location": "plant-north",
                "reading_sum": 12.0,
                "reading_count": 1,
                "reading_min": 12.0,
                "reading_max": 12.0,
            }
        ]
        unmatched = aggregate_metrics(
            rows,
            selected_location="nonexistent-zone",
            window_seconds=300,
            now_utc=now_utc,
        )
        self.assertEqual(unmatched.total_readings, 0)
        self.assertIn("plant-north", unmatched.available_locations)


if __name__ == "__main__":
    unittest.main()
