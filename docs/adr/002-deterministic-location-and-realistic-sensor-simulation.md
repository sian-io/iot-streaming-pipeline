## ADR 002: Deterministic Location Dimension and Realistic Sensor Simulation

* **Status:** Accepted
* **Date:** 2026-12-27

### Context

Previously, `app/iot_producer.py` derived only `type` via Python's salted built-in `hash(sensor_id) % 4` and emitted uniform random noise (`random.uniform`) with no `location` attribute. At 3,500 msgs/s, the 1-second average of uniform random values collapses into a flat line near the midpoint of each sensor range, offering no meaningful signal patterns or regional comparisons for an operational dashboard. Existing `cassandra_data` volumes and in-flight Kafka messages may also predate the `location` field.

### Alternatives Considered

1. **Keep uniform random generation and omit `location`**: Preserves the producer unchanged, but prevents location filtering and leaves operational charts visually flat.
2. **Use Python built-in `hash(sensor_id)` for both `type` and `location`**: Fails determinism across processes (due to `PYTHONHASHSEED` randomization) and correlates `type` with `location` if the same modulo value is shared across 4 types and 4 locations.
3. **Independent SHA-256 `(type, location)` derivation + structured signal model + idempotent schema migration**: Derives both dimensions deterministically from separate SHA-256 digest bytes, models per-location baselines with smooth drift, transient spikes/sags, and Gaussian noise, and migrates Cassandra safely with `IF NOT EXISTS`.

### Decision

Extract pure-Python simulation logic into **`app/sensor_simulation.py`** (stdlib only, no new dependencies in `app/requirements.txt`) and evolve the producer/consumer/schema contract backward-compatibly:

* **Independent deterministic attributes**: Compute `digest = hashlib.sha256(sensor_id.encode("utf-8")).digest()`; map `SENSOR_TYPES[digest[0] % 4]` (`temperature`, `humidity`, `voltage`, `pressure`) and `LOCATIONS[digest[1] % 4]` (`plant-north`, `plant-south`, `warehouse-east`, `datacenter-west`), populating all 16 `(type, location)` combinations uniformly and reproducibly.
* **Realistic signal model**: Assign each `(type, location)` a distinct baseline, slow sinusoidal drift (110s–240s periods visible inside a 5-minute window), staggered periodic half-sine zone spikes/sags (~12s duration every 75s–110s), and per-reading Gaussian noise clamped to physical bounds and rounded to 2 decimals.
* **Kafka partitioning**: Produce messages with `key=sensor_id.encode("utf-8")` to preserve per-sensor partition ordering and balance traffic across scaled consumers.
* **Idempotent Cassandra 4.1 migration**: Include `location TEXT` in `CREATE TABLE IF NOT EXISTS sensor_readings` and run `ALTER TABLE sensor_readings ADD IF NOT EXISTS location TEXT;` in `infra/cassandra/init.cql` so fresh and pre-existing `cassandra_data` volumes converge cleanly.
* **Consumer fallback**: `parse_sensor_payload` (`app/metrics_rollup.py`) defaults missing or empty `location` fields to `"unknown"` so legacy Kafka payloads never crash ingestion.

### Consequences

* **Positive:** Time-series charts exhibit distinct per-location baselines, periodic drift, and visible transient anomalies; sensor attributes are deterministic across restarts and tests; existing volumes and legacy messages remain compatible.
* **Negative:** Slight increase in CPU work per generated message (SHA-256 is precomputed once per sensor at startup; only `sin`/`gauss` execute per reading) and one extra `TEXT` column on `sensor_readings`.
