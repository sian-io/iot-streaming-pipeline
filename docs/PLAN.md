# Implementation Plan: Real-Time Streamlit Operational Dashboard, Rollups, Docs & CI

## 1. Starting Point & End Goal

**Starting point:**
- `infra/cassandra/init.cql` defines only `iot_data.sensor_readings` with `PRIMARY KEY ((sensor_id), reading_time)` and no `location` column or rollup table.
- `app/iot_producer.py` derives `type` via Python's non-deterministic `hash(sensor_id) % 4` and emits uniform random values (`random.uniform`) without a message key or `location` attribute.
- `app/iot_consumer.py` writes raw readings asynchronously into `sensor_readings` with no rollup aggregation.
- `docker-compose.yaml` runs `kafka`, `kafka-ui`, `cassandra`, `init-cassandra`, `producer`, and `consumer`, with no operational dashboard service.
- `README.md` contains an outdated 8 GB host RAM note and describes only temperature and humidity under the producer summary.
- No automated unit tests, `docs/` structure, or GitHub Actions CI workflow exist.

**Target end state:**
1. **Cassandra 4.1 Schema Evolution (`infra/cassandra/init.cql`)**:
   - Idempotently adds `location TEXT` to `sensor_readings` (both in `CREATE TABLE IF NOT EXISTS` and via `ALTER TABLE sensor_readings ADD IF NOT EXISTS location TEXT;`).
   - Adds query-driven 1-second rollup table `sensor_metrics_1s` partitioned by `(type, hour_bucket)` with clustering `(bucket_ts DESC, location ASC, consumer_id ASC)` and `default_time_to_live = 86400`.
2. **Deterministic Location & Realistic Signal Simulation (`app/sensor_simulation.py`, `app/iot_producer.py`)**:
   - Pure-Python stdlib simulation module assigning independent `(type, location)` from separate SHA-256 bytes across 16 pairs (`temperature`, `humidity`, `voltage`, `pressure` × `plant-north`, `plant-south`, `warehouse-east`, `datacenter-west`).
   - Per-location baselines, smooth periodic drift, staggered zone-level transient spikes/sags, Gaussian noise, physical bounds clamping, and Kafka `key=sensor_id`.
3. **Conflict-Free Consumer Rollups (`app/metrics_rollup.py`, `app/iot_consumer.py`)**:
   - Persists `location` (defaulting legacy missing fields to `"unknown"`) into `sensor_readings`.
   - Maintains a cumulative 1-second `MetricsRollupBuffer` (10s clean-bucket retention for straggler messages, 1,000-bucket cap) and flushes dirty rows per unique `consumer_id` every `ROLLUP_FLUSH_INTERVAL_SECONDS` (default `1.0s`), including idle polls and shutdown.
4. **Decoupled Real-Time Streamlit Dashboard (`dashboard/`, `:8501`)**:
   - Separate `python:3.11-slim` Docker service reading strictly from `sensor_metrics_1s` over a rolling 5-minute window (default 2s `@st.fragment` auto-refresh).
   - Location filter, auto-refresh toggle, freshness indicator, 5 operational KPIs, and a 2×2 grid of layered Altair time-series charts (`avg` line + `min`–`max` band, `zero=False`).
5. **Docs, Unit Tests & GitHub Actions CI**:
   - `docs/AGENTS.md`, `docs/PLAN.md`, and 3 ADRs (`docs/adr/001`–`003`), matching `sales-data-pipeline` conventions.
   - Stdlib `unittest` suites under `tests/` compatible with `pytest` (`pytest.ini`).
   - Two-job GitHub Actions workflow (`.github/workflows/ci.yaml`) verifying unit tests plus live `--scale consumer=2` Docker Compose E2E ingestion, rollup aggregation, and `init.cql` idempotency.
   - Updated English `README.md` with Mermaid diagrams, ADR links, dashboard docs, and without the outdated 8 GB host RAM note.

---

## 2. Target Architecture

### System Flow

```mermaid
flowchart LR
    PR["Producer (app/iot_producer.py)<br/>SHA-256 (type, location)<br/>Realistic signal simulation"]
    KF["Apache Kafka (KRaft, :9092/:9094)<br/>Topic: iot_sensor_data<br/>12 partitions, key=sensor_id"]
    UI["Kafka UI (:8080)"]
    CO["Scaled Consumers (consumer=N)<br/>app/iot_consumer.py<br/>1s cumulative rollup buffer"]
    subgraph CS["Apache Cassandra 4.1 (iot_data, :9042)"]
        RAW["sensor_readings<br/>PK: ((sensor_id), reading_time)<br/>Raw telemetry + location"]
        ROL["sensor_metrics_1s<br/>PK: ((type, hour_bucket),<br/>bucket_ts, location, consumer_id)<br/>TTL: 86400s"]
    end
    DB["Streamlit Dashboard (:8501)<br/>@st.fragment auto-refresh (2s)<br/>Rollup-only queries"]

    PR -->|"JSON + key=sensor_id"| KF
    KF --> UI
    KF -->|"Consumer group:<br/>iot_data_consumers"| CO
    CO -->|"async raw inserts"| RAW
    CO -->|"periodic 1s rollup upserts"| ROL
    ROL -->|"5-min weighted aggregation"| DB
```

### Cassandra Data Model (`iot_data` keyspace)

```mermaid
erDiagram
    sensor_readings {
        uuid sensor_id PK
        timestamp reading_time CK
        text type
        text location
        float reading
    }
    sensor_metrics_1s {
        text type PK
        timestamp hour_bucket PK
        timestamp bucket_ts CK
        text location CK
        text consumer_id CK
        double reading_sum
        bigint reading_count
        float reading_min
        float reading_max
    }
```

---

## 3. Component & Metric Specifications

### 3.1 Sensor Simulation (`app/sensor_simulation.py`)
- `SENSOR_TYPES`: `("temperature", "humidity", "voltage", "pressure")`
- `LOCATIONS`: `("plant-north", "plant-south", "warehouse-east", "datacenter-west")`
- `derive_sensor_attributes(sensor_id)` hashes UTF-8 bytes with SHA-256 (`digest[0] % 4` for `type`, `digest[1] % 4` for `location`).
- Distinct per-location baselines with sinusoidal drift (110–240s periods), staggered half-sine transient spikes/sags (~12s every 75–110s), and Gaussian noise clamped to physical bounds:
  - `temperature` (°C): `34.0` / `31.0` / `26.0` / `21.5`, clamped `[15.0, 55.0]`
  - `humidity` (%): `52.0` / `64.0` / `72.0` / `42.0`, clamped `[10.0, 100.0]`
  - `voltage` (V): `11.85` / `12.00` / `12.10` / `12.25`, clamped `[10.5, 13.5]`
  - `pressure` (Pa): `185000.0` / `155000.0` / `101500.0` / `102500.0`, clamped `[30000.0, 260000.0]`

### 3.2 Consumer Rollup Accumulator (`app/metrics_rollup.py`)
- Key: `(sensor_type, location, bucket_ts_ms)` where `bucket_ts_ms = (reading_time_ms // 1_000) * 1_000` and `hour_bucket_ms = (reading_time_ms // 3_600_000) * 3_600_000`.
- Tracks cumulative `reading_sum`, `reading_count`, `reading_min`, `reading_max`, `dirty`, and `last_updated_monotonic`.
- Clean buckets remain cached for `evict_after_sec=10.0` (capped at `max_buckets=1000`) so late/straggler messages emit updated cumulative totals instead of overwriting earlier counts.
- `parse_sensor_payload` defaults missing or empty `location` to `"unknown"`.

### 3.3 Dashboard Metrics & KPIs (`dashboard/metrics_service.py`)
- Queries `sensor_metrics_1s` per `(type, hour_bucket)` overlapping `[now_utc - window, now_utc]` (1 partition normally, 2 across an hour boundary).
- Normalizes naive UTC `datetime` values returned by `cassandra-driver` via `ensure_utc`.
- Combines partial consumer rows (and locations when filter is `"All"`) using exact weighted means: `sum(reading_sum) / sum(reading_count)`.
- `ingestion_rate_per_sec`: `total_readings / elapsed_span` where `elapsed_span = min(window_seconds, max(1.0, (now_utc - oldest_bucket_ts).total_seconds()))`.
- `seconds_since_last_bucket`: `max(0.0, (now_utc - newest_bucket_ts).total_seconds())`.

---

## 4. Target Folder Structure

```text
iot-streaming-pipeline/
├── .github/
│   └── workflows/
│       └── ci.yaml                     # Two-job CI: unit-tests + E2E Compose (--scale consumer=2)
├── app/
│   ├── __init__.py
│   ├── Dockerfile                      # python:3.11-slim (producer & consumer)
│   ├── iot_consumer.py                 # Raw inserts + periodic 1s rollup flushes
│   ├── iot_producer.py                 # Kafka producer using sensor_simulation
│   ├── metrics_rollup.py               # Stdlib cumulative 1s rollup buffer & payload parser
│   ├── requirements.txt                # confluent-kafka, cassandra-driver
│   └── sensor_simulation.py            # Stdlib SHA-256 (type, location) & signal model
├── dashboard/
│   ├── __init__.py
│   ├── Dockerfile                      # python:3.11-slim Streamlit service (:8501)
│   ├── app.py                          # Real-time @st.fragment UI + 2x2 Altair charts
│   ├── metrics_service.py              # Stdlib rollup query & weighted aggregation layer
│   └── requirements.txt                # streamlit>=1.50,<2, cassandra-driver, pandas, altair
├── docs/
│   ├── AGENTS.md
│   ├── PLAN.md
│   └── adr/
│       ├── 001-cassandra-rollup-table-for-realtime-dashboard.md
│       ├── 002-deterministic-location-and-realistic-sensor-simulation.md
│       └── 003-decoupled-streamlit-operational-dashboard.md
├── infra/
│   └── cassandra/
│       └── init.cql                    # Idempotent schema + location + sensor_metrics_1s
├── tests/
│   ├── __init__.py
│   ├── test_consumer.py
│   ├── test_dashboard.py
│   └── test_producer.py
├── docker-compose.yaml
├── LICENSE
├── pytest.ini
└── README.md
```

---

## 5. Phased Implementation Checklist

- [x] **Task 1 — Repository Documentation Structure (`docs/`)**: Add `docs/AGENTS.md`, `docs/PLAN.md`, and 3 `Proposed` ADRs mirroring `sales-data-pipeline`.
- [x] **Task 2 — Cassandra Schema Evolution (`infra/cassandra/init.cql`)**: Add `location TEXT` (table + `ALTER TABLE ... ADD IF NOT EXISTS`) and `sensor_metrics_1s` with 24h TTL.
- [x] **Task 3 — Deterministic Location & Realistic Sensor Simulation (`producer`)**: Add `app/sensor_simulation.py`, update `app/iot_producer.py` (`key=sensor_id`, precomputed fleet) and `app/Dockerfile`, with unit tests in `tests/test_producer.py`.
- [x] **Task 4 — Consumer `location` Persistence & 1s Rollup Buffer (`consumer`)**: Add `app/metrics_rollup.py`, update `app/iot_consumer.py` (unique `consumer_id`, `"unknown"` fallback, idle & shutdown flushes) and `app/Dockerfile`, with unit tests in `tests/test_consumer.py`.
- [ ] **Task 5 — Real-Time Operational Streamlit Dashboard (`dashboard/`)**: Build `dashboard/metrics_service.py`, `dashboard/app.py`, `dashboard/requirements.txt`, `dashboard/Dockerfile`, and unit tests in `tests/test_dashboard.py`.
- [ ] **Task 6 — Docker Compose Orchestration (`docker-compose.yaml`)**: Add `dashboard` service (`:8501`) and parameterize `PRODUCER_TARGET_RATE=${PRODUCER_TARGET_RATE:-3500}` while keeping Cassandra memory limits untouched.
- [ ] **Task 7 — GitHub Actions CI & Portfolio README**: Add `pytest.ini`, `.github/workflows/ci.yaml`, and update `README.md` (remove 8 GB RAM note, fix sensor list, add diagrams/ADRs/dashboard/testing docs).
- [ ] **Task 8 — E2E Clean-Volume Verification & ADR Acceptance**: Run unit tests, live `--scale consumer=2` Docker Compose E2E checks, `init.cql` idempotency re-run, and promote ADRs `001`–`003` to `Accepted`.

---

## 6. Verification Criteria

1. **Unit tests**: `python3 -m unittest discover -s tests -v` (and `python -m pytest -v` in CI) passes all 12 tests with zero third-party host dependencies.
2. **Docker Compose config & build**: `docker compose config -q` exits `0`; `PRODUCER_TARGET_RATE=200 docker compose up -d --build --scale consumer=2` boots healthy `kafka`, `cassandra`, `init-cassandra` (exit code `0`), `producer`, 2 `consumer` replicas, and `dashboard` (`http://localhost:8501/_stcore/health` returns `ok`).
3. **Live ingestion, scaling & rollup accuracy**: `sensor_readings` contains rows with non-null `location`; `sensor_metrics_1s` contains rows from `>= 2` distinct `consumer_id` values; `fetch_window_rows` + `aggregate_metrics` returns non-`None` averages for all 4 sensor types, and filtering to a single location scopes counts strictly below the unfiltered total (`0 < filtered < all`).
4. **Schema idempotency**: Re-running `docker compose run --rm init-cassandra` against the initialized volume exits `0`.
