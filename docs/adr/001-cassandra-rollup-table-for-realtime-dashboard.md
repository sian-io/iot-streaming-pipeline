## ADR 001: Cassandra 1-Second Rollup Table for Real-Time Dashboard

* **Status:** Proposed
* **Date:** 2026-12-27

### Context

The raw telemetry table `iot_data.sensor_readings` is partitioned by `(sensor_id)` with clustering key `reading_time DESC` to sustain high-throughput writes across 1,000 simulated sensors at `PRODUCER_TARGET_RATE=3500`. That write-optimized layout cannot serve global 5-minute operational aggregations across all sensors and locations without `ALLOW FILTERING` scans or transferring up to ~1 million raw rows on every dashboard refresh. The pipeline also supports horizontal consumer scaling via `docker compose up --scale consumer=N`, so any rollup write path must avoid lost updates across parallel consumer replicas and straggler messages.

### Alternatives Considered

1. **Direct Kafka consumer inside Streamlit**: Adds a separate consumer group reading `iot_sensor_data` in a background thread inside the dashboard container. Rejected because it reflects Kafka traffic rather than what `consumer` actually persisted to Cassandra, starts empty on container restart (or replays ~1M messages), and forces single-process Python GIL contention between 3,500 msgs/s decoding and UI rendering.
2. **Dual-write raw readings to a time-bucketed Cassandra table**: Duplicates every incoming row into a second time-indexed table. Rejected because it doubles Cassandra write load (7,000 writes/s at default rate) and still forces Streamlit to fetch up to ~1M rows per refresh.
3. **Consumer-maintained 1-second cumulative rollup table (`sensor_metrics_1s`) in Cassandra**: Consumers accumulate `(sum, count, min, max)` per `(type, location, bucket_ts)` in memory and flush dirty buckets every second to a query-driven rollup table keyed by `((type, hour_bucket), bucket_ts, location, consumer_id)` with a 24-hour TTL.

### Decision

Adopt a **query-driven 1-second rollup table (`iot_data.sensor_metrics_1s`)** in Cassandra 4.1 maintained by `iot_consumer.py`:

* **Key design**: `PRIMARY KEY ((type, hour_bucket), bucket_ts, location, consumer_id)` with `CLUSTERING ORDER BY (bucket_ts DESC, location ASC, consumer_id ASC)` and `default_time_to_live = 86400`.
  * `hour_bucket` bounds each partition to 1 hour per sensor type.
  * `consumer_id` (`<hostname>-<8-char-hex>`) isolates writes across `--scale consumer=N` replicas so parallel consumers never overwrite each other's rows.
* **Cumulative buffer with late-message retention**: `MetricsRollupBuffer` (`app/metrics_rollup.py`) keeps flushed clean buckets in memory for `10.0s` (capped at `1000` buckets). When a straggler message lands within that window, the buffer adds to the existing totals and upserts the cumulative row rather than overwriting prior counts.
* **Weighted aggregation on read**: The dashboard combines partial consumer rows using exact weighted averages (`sum(reading_sum) / sum(reading_count)`), `min(reading_min)`, and `max(reading_max)`.
* **Flush reliability**: Dirty buckets flush every `ROLLUP_FLUSH_INTERVAL_SECONDS` (default `1.0s`), evaluated on every poll loop iteration including idle `poll() is None` returns, plus a synchronous final flush in `finally:` on shutdown.

### Consequences

* **Positive:** Dashboard reflects actual persisted Cassandra ingestion, opens pre-populated with the last 5 minutes on restart, adds <2% extra write operations, scales conflict-free across `consumer` replicas, and keeps the Streamlit container stateless and lightweight.
* **Negative:** Introduces ~1–2 seconds of rollup flush latency and a small in-memory buffer per consumer process. Historical rollups expire automatically after 24 hours via table TTL, while raw rows remain intact in `sensor_readings`.
