import random
import unittest
import uuid

from app.sensor_simulation import (
    LOCATIONS,
    SENSOR_TYPES,
    derive_sensor_attributes,
    generate_sensor_reading,
)


class TestSensorSimulation(unittest.TestCase):
    def test_derive_sensor_attributes_is_deterministic_and_valid(self):
        sid = "550e8400-e29b-41d4-a716-446655440000"
        first = derive_sensor_attributes(sid)
        second = derive_sensor_attributes(sid)
        self.assertEqual(first, second)
        self.assertIn(first[0], SENSOR_TYPES)
        self.assertIn(first[1], LOCATIONS)

    def test_derive_sensor_attributes_covers_all_type_location_combinations(self):
        pairs = {
            derive_sensor_attributes(str(uuid.UUID(int=i)))
            for i in range(500)
        }
        self.assertEqual(len(pairs), len(SENSOR_TYPES) * len(LOCATIONS))

    def test_generate_sensor_reading_schema_and_bounds(self):
        bounds = {
            "temperature": (15.0, 55.0),
            "humidity": (10.0, 100.0),
            "voltage": (10.5, 13.5),
            "pressure": (30000.0, 260000.0),
        }
        rng = random.Random(42)
        for stype, (lo, hi) in bounds.items():
            for loc in LOCATIONS:
                for t in range(0, 300, 15):
                    rec = generate_sensor_reading(
                        "sensor-1",
                        now_sec=float(t),
                        rng=rng,
                        sensor_type=stype,
                        location=loc,
                    )
                    self.assertEqual(
                        set(rec.keys()),
                        {"sensor_id", "reading_time", "type", "location", "reading"},
                    )
                    self.assertEqual(rec["reading_time"], t * 1000)
                    self.assertEqual(rec["type"], stype)
                    self.assertEqual(rec["location"], loc)
                    self.assertGreaterEqual(rec["reading"], lo)
                    self.assertLessEqual(rec["reading"], hi)

    def test_locations_have_distinct_mean_baselines_and_time_variation(self):
        rng = random.Random(123)
        north_vals = [
            generate_sensor_reading(
                "s",
                now_sec=float(t),
                rng=rng,
                sensor_type="temperature",
                location="plant-north",
            )["reading"]
            for t in range(0, 300)
        ]
        dc_vals = [
            generate_sensor_reading(
                "s",
                now_sec=float(t),
                rng=rng,
                sensor_type="temperature",
                location="datacenter-west",
            )["reading"]
            for t in range(0, 300)
        ]
        self.assertGreater(
            sum(north_vals) / len(north_vals) - sum(dc_vals) / len(dc_vals),
            8.0,
        )
        self.assertGreater(max(north_vals) - min(north_vals), 6.0)


if __name__ == "__main__":
    unittest.main()
