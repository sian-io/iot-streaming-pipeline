from __future__ import annotations

from dataclasses import dataclass
import hashlib
import math
import random
import time

SENSOR_TYPES: tuple[str, ...] = ("temperature", "humidity", "voltage", "pressure")
LOCATIONS: tuple[str, ...] = (
    "plant-north",
    "plant-south",
    "warehouse-east",
    "datacenter-west",
)

PHYSICAL_BOUNDS: dict[str, tuple[float, float]] = {
    "temperature": (15.0, 55.0),
    "humidity": (10.0, 100.0),
    "voltage": (10.5, 13.5),
    "pressure": (30000.0, 260000.0),
}


@dataclass(frozen=True, slots=True)
class SignalProfile:
    baseline: float
    drift_amp: float
    drift_period_sec: float
    phase_rad: float
    noise_sigma: float
    spike_delta: float
    spike_period_sec: float
    spike_offset_sec: float
    spike_duration_sec: float = 12.0


SIGNAL_PROFILES: dict[tuple[str, str], SignalProfile] = {
    # Temperature (°C)
    ("temperature", "plant-north"): SignalProfile(34.0, 3.5, 180.0, 0.0, 0.55, 6.0, 85.0, 10.0),
    ("temperature", "plant-south"): SignalProfile(31.0, 3.0, 150.0, 1.1, 0.50, 5.0, 95.0, 32.0),
    ("temperature", "warehouse-east"): SignalProfile(26.0, 2.0, 210.0, 2.3, 0.40, 4.0, 105.0, 55.0),
    ("temperature", "datacenter-west"): SignalProfile(21.5, 1.0, 120.0, 3.8, 0.25, 3.0, 110.0, 72.0),
    # Humidity (% relative humidity)
    ("humidity", "plant-north"): SignalProfile(52.0, 5.5, 190.0, 0.4, 1.10, 9.0, 90.0, 18.0),
    ("humidity", "plant-south"): SignalProfile(64.0, 6.0, 160.0, 1.7, 1.20, 8.0, 80.0, 40.0),
    ("humidity", "warehouse-east"): SignalProfile(72.0, 4.5, 220.0, 2.8, 1.00, 7.0, 100.0, 62.0),
    ("humidity", "datacenter-west"): SignalProfile(42.0, 2.5, 140.0, 4.2, 0.60, 5.0, 108.0, 25.0),
    # Voltage (V)
    ("voltage", "plant-north"): SignalProfile(11.85, 0.12, 130.0, 0.6, 0.04, -0.45, 75.0, 14.0),
    ("voltage", "plant-south"): SignalProfile(12.00, 0.10, 170.0, 2.0, 0.03, -0.35, 88.0, 36.0),
    ("voltage", "warehouse-east"): SignalProfile(12.10, 0.08, 200.0, 3.1, 0.03, -0.30, 96.0, 58.0),
    ("voltage", "datacenter-west"): SignalProfile(12.25, 0.05, 110.0, 4.9, 0.02, -0.15, 105.0, 78.0),
    # Pressure (Pa)
    ("pressure", "plant-north"): SignalProfile(185000.0, 7500.0, 165.0, 0.3, 1200.0, 18000.0, 82.0, 12.0),
    ("pressure", "plant-south"): SignalProfile(155000.0, 6000.0, 195.0, 1.5, 1000.0, 14000.0, 92.0, 38.0),
    ("pressure", "warehouse-east"): SignalProfile(101500.0, 1800.0, 240.0, 2.6, 350.0, 4500.0, 102.0, 60.0),
    ("pressure", "datacenter-west"): SignalProfile(102500.0, 1200.0, 145.0, 4.0, 250.0, 3000.0, 110.0, 82.0),
}


def derive_sensor_attributes(sensor_id: str) -> tuple[str, str]:
    digest = hashlib.sha256(sensor_id.encode("utf-8")).digest()
    sensor_type = SENSOR_TYPES[digest[0] % len(SENSOR_TYPES)]
    location = LOCATIONS[digest[1] % len(LOCATIONS)]
    return sensor_type, location


def generate_sensor_reading(
    sensor_id: str,
    now_sec: float | None = None,
    rng: random.Random | None = None,
    sensor_type: str | None = None,
    location: str | None = None,
) -> dict[str, object]:
    if sensor_type is None or location is None:
        derived_type, derived_location = derive_sensor_attributes(sensor_id)
        sensor_type = derived_type if sensor_type is None else sensor_type
        location = derived_location if location is None else location

    t = time.time() if now_sec is None else now_sec
    profile = SIGNAL_PROFILES[(sensor_type, location)]
    lo, hi = PHYSICAL_BOUNDS[sensor_type]
    rand = random if rng is None else rng

    drift = profile.drift_amp * math.sin(
        (2.0 * math.pi * t / profile.drift_period_sec) + profile.phase_rad
    )

    spike = 0.0
    pos = (t + profile.spike_offset_sec) % profile.spike_period_sec
    if 0.0 <= pos < profile.spike_duration_sec:
        spike = profile.spike_delta * math.sin(math.pi * pos / profile.spike_duration_sec)

    noise = rand.gauss(0.0, profile.noise_sigma)
    value = min(hi, max(lo, profile.baseline + drift + spike + noise))

    return {
        "sensor_id": sensor_id,
        "reading_time": int(t * 1000),
        "type": sensor_type,
        "location": location,
        "reading": round(value, 2),
    }
