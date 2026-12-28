import unittest
from uuid import UUID

from app.metrics_rollup import MetricsRollupBuffer, parse_sensor_payload


class TestMetricsRollup(unittest.TestCase):
    def test_add_and_drain_computes_hour_and_second_buckets_and_stats(self):
        buf = MetricsRollupBuffer(evict_after_sec=10.0, max_buckets=100)
        ts_ms = 1_798_374_896_789
        buf.add("temperature", "plant-north", ts_ms, 30.0, now_monotonic=100.0)
        buf.add("temperature", "plant-north", ts_ms + 150, 36.0, now_monotonic=100.2)

        records = buf.drain_dirty(now_monotonic=101.0)
        self.assertEqual(len(records), 1)
        rec = records[0]
        self.assertEqual(rec.sensor_type, "temperature")
        self.assertEqual(rec.location, "plant-north")
        self.assertEqual(rec.bucket_ts_ms, (ts_ms // 1_000) * 1_000)
        self.assertEqual(rec.hour_bucket_ms, (ts_ms // 3_600_000) * 3_600_000)
        self.assertAlmostEqual(rec.reading_sum, 66.0)
        self.assertEqual(rec.reading_count, 2)
        self.assertAlmostEqual(rec.reading_min, 30.0)
        self.assertAlmostEqual(rec.reading_max, 36.0)
        self.assertEqual(buf.drain_dirty(now_monotonic=102.0), [])
        self.assertEqual(len(buf), 1)

    def test_late_message_accumulates_cumulatively_instead_of_overwriting(self):
        buf = MetricsRollupBuffer(evict_after_sec=10.0, max_buckets=100)
        ts_ms = 1_798_374_896_100
        buf.add("voltage", "plant-south", ts_ms, 12.0, now_monotonic=10.0)
        buf.add("voltage", "plant-south", ts_ms + 50, 12.2, now_monotonic=10.1)
        first = buf.drain_dirty(now_monotonic=11.0)
        self.assertEqual(first[0].reading_count, 2)

        buf.add("voltage", "plant-south", ts_ms + 800, 11.6, now_monotonic=13.0)
        second = buf.drain_dirty(now_monotonic=14.0)
        self.assertEqual(len(second), 1)
        self.assertEqual(second[0].reading_count, 3)
        self.assertAlmostEqual(second[0].reading_sum, 35.8)
        self.assertAlmostEqual(second[0].reading_min, 11.6)
        self.assertAlmostEqual(second[0].reading_max, 12.2)

    def test_evicts_expired_and_enforces_max_buckets_cap(self):
        buf = MetricsRollupBuffer(evict_after_sec=5.0, max_buckets=2)
        buf.add("temperature", "plant-north", 1_000, 25.0, now_monotonic=1.0)
        buf.add("temperature", "plant-north", 2_000, 26.0, now_monotonic=2.0)
        buf.add("temperature", "plant-north", 3_000, 27.0, now_monotonic=3.0)
        records = buf.drain_dirty(now_monotonic=3.5)
        self.assertEqual(len(records), 3)
        self.assertLessEqual(len(buf), 2)
        self.assertEqual(buf.drain_dirty(now_monotonic=10.0), [])
        self.assertEqual(len(buf), 0)

    def test_extract_message_fields_defaults_missing_location_to_unknown(self):
        sid = "550e8400-e29b-41d4-a716-446655440000"
        sensor_id, reading_time, stype, location, reading = parse_sensor_payload(
            {"sensor_id": sid, "reading_time": 1000, "type": "humidity", "reading": 55.5}
        )
        self.assertEqual(sensor_id, UUID(sid))
        self.assertEqual(reading_time, 1000)
        self.assertEqual(stype, "humidity")
        self.assertEqual(location, "unknown")
        self.assertAlmostEqual(reading, 55.5)


if __name__ == "__main__":
    unittest.main()
