# IoT Real-Time Data Streaming Pipeline

[![CI](https://github.com/sian-io/iot-streaming-pipeline/actions/workflows/ci.yaml/badge.svg)](https://github.com/sian-io/iot-streaming-pipeline/actions/workflows/ci.yaml)

High-throughput IoT telemetry pipeline built with **Apache Kafka (KRaft)**, **Apache Cassandra 4.1**, **Python 3.11**, and **Streamlit**. Simulated sensors publish realistic readings across four metric types and four locations into a 12-partition Kafka topic. Horizontally scalable Python consumers persist raw rows to `sensor_readings` and maintain conflict-free 1-second cumulative rollups in `sensor_metrics_1s`, powering a decoupled real-time operational dashboard (`:8501`).

## Operational Dashboard

![IoT Real-Time Operational Dashboard](docs/assets/dashboard-demo.gif)

## System Architecture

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

- **Producer** (`app/iot_producer.py`, `app/sensor_simulation.py`): Simulates 1,000 sensors generating `temperature`, `humidity`, `voltage`, and `pressure` readings across four locations (`plant-north`, `plant-south`, `warehouse-east`, `datacenter-west`) with configurable throughput, per-location baselines, smooth periodic drift, staggered transient spikes/sags, and Gaussian noise.
- **Message Broker**: Single-node Apache Kafka running in KRaft mode with 12 partitions for balanced consumer group scaling.
- **Consumers** (`app/iot_consumer.py`, `app/metrics_rollup.py`): Python consumer group persisting raw telemetry to Cassandra and flushing conflict-free 1-second cumulative rollups per `consumer_id`.
- **Storage**: Apache Cassandra 4.1 storing raw time-series rows in `sensor_readings` and query-driven 1-second rollups (24-hour TTL) in `sensor_metrics_1s`.
- **Dashboard** (`dashboard/`): Standalone Streamlit service displaying rolling 5-minute operational KPIs, ingestion freshness, and a 2×2 Altair time-series grid (`avg` line + `min`–`max` band) filterable by `location`.

## Data Model (`iot_data` keyspace)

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

### Deterministic Sensor Attributes

Each `sensor_id` is hashed with SHA-256 (`app/sensor_simulation.py`). Separate digest bytes derive `type` (`digest[0] % 4`) and `location` (`digest[1] % 4`), ensuring reproducible, statistically independent coverage across all 16 `(type, location)` pairs without an external metadata lookup table.

### Schema Migration & Rollups

`infra/cassandra/init.cql` is idempotent on both fresh and pre-existing `cassandra_data` volumes:
- Adds `location TEXT` to `sensor_readings` using Cassandra 4.1's `ALTER TABLE ... ADD IF NOT EXISTS`.
- Creates `sensor_metrics_1s` with `default_time_to_live = 86400` (24 hours). Including `consumer_id` in the clustering key isolates writes when scaling consumers horizontally.

## Project Structure

```text
├── .github
│   └── workflows
│       └── ci.yaml
├── app
│   ├── __init__.py
│   ├── Dockerfile
│   ├── iot_consumer.py
│   ├── iot_producer.py
│   ├── metrics_rollup.py
│   ├── requirements.txt
│   └── sensor_simulation.py
├── dashboard
│   ├── __init__.py
│   ├── app.py
│   ├── Dockerfile
│   ├── metrics_service.py
│   └── requirements.txt
├── docs
│   ├── adr
│   │   ├── 001-cassandra-rollup-table-for-realtime-dashboard.md
│   │   ├── 002-deterministic-location-and-realistic-sensor-simulation.md
│   │   └── 003-decoupled-streamlit-operational-dashboard.md
│   ├── assets
│   │   └── dashboard-demo.gif
│   ├── AGENTS.md
│   └── PLAN.md
├── infra
│   └── cassandra
│       └── init.cql
├── tests
│   ├── __init__.py
│   ├── test_consumer.py
│   ├── test_dashboard.py
│   └── test_producer.py
├── docker-compose.yaml
├── LICENSE
├── pytest.ini
└── README.md
```

## Engineering Decisions & Optimizations

- **Optimized Partitioning Strategy**: The `iot_sensor_data` topic uses 12 partitions (divisible by 1, 2, 3, 4, 6, and 12) and keys messages by `sensor_id` for per-sensor ordering and even rebalancing.
- **Query-Driven Rollups**: Instead of scanning `sensor_readings` with `ALLOW FILTERING`, the dashboard reads only pre-aggregated 1-second buckets from `sensor_metrics_1s`, computing exact weighted averages across consumers.
- **Late-Message Safety**: Each consumer retains recently flushed clean buckets in memory for 10 seconds so stragglers emit updated cumulative totals rather than overwriting prior counts.
- **Backpressure Handling**: Producer throughput is dynamically configurable via `PRODUCER_TARGET_RATE`.

## Prerequisites

- Docker & Docker Compose
- Python 3.11+ (optional, for running unit tests locally)

## Getting Started

1. **Clone the repository**
   ```sh
   git clone https://github.com/sian-io/iot-streaming-pipeline.git
   ```

2. **Start the pipeline and dashboard**
   ```sh
   docker compose up -d --build
   ```

3. **Open services**

| Service | URL / Connection | Notes |
|---|---|---|
| Streamlit Dashboard | `http://localhost:8501` | Rolling 5-minute KPIs and 2×2 time-series charts with `location` filter and auto-refresh |
| Kafka UI | `http://localhost:8080` | Topic lag, partitions, and broker status |
| Cassandra | `localhost:9042` | Keyspace `iot_data`, tables `sensor_readings` and `sensor_metrics_1s` |

## Scalability

Scale consumers horizontally with `--scale`. The Kafka consumer group automatically rebalances partitions across active instances, and each replica writes rollups under its own unique `consumer_id`:

```sh
docker compose up -d --build --scale consumer=3
```

## Configuration

| Variable | Service | Default | Description |
|---|---|---|---|
| `PRODUCER_TARGET_RATE` | `producer` | `3500` | Target messages sent per second (overridable via host env var) |
| `KAFKA_NUM_PARTITIONS` | `kafka` | `12` | Topic partition count (keep `>=` consumer replicas to utilize all instances) |
| `MAX_HEAP_SIZE` / `HEAP_NEWSIZE` | `cassandra` | `1536M` / `384M` | Cassandra JVM heap and young generation sizing (`deploy.resources.limits.memory: 3500M`) |
| `ROLLUP_FLUSH_INTERVAL_SECONDS` | `consumer` | `1.0` | Interval between cumulative 1-second rollup flushes to `sensor_metrics_1s` |
| `DASHBOARD_WINDOW_MINUTES` | `dashboard` | `5` | Rolling lookback window queried by the Streamlit dashboard |
| `DASHBOARD_REFRESH_SECONDS` | `dashboard` | `2` | Auto-refresh cadence for the live Streamlit fragment |

## Monitoring

- **Operational Dashboard**: `http://localhost:8501` (ingestion rate, data freshness, per-metric weighted avg and min–max trends).
- **Kafka UI**: `http://localhost:8080` (consumer lag and broker status).
- **Container Resource Usage**: `docker stats`
- **Consumer Logs**: `docker compose logs -f consumer`
- **Cassandra CQL Shell**:
  ```sh
  docker exec -it cassandra cqlsh
  USE iot_data;
  SELECT * FROM sensor_readings LIMIT 20;
  SELECT * FROM sensor_metrics_1s LIMIT 20;
  ```

## Architecture Decision Records (ADRs)

| ADR | Title | Status |
|---|---|---|
| [001](docs/adr/001-cassandra-rollup-table-for-realtime-dashboard.md) | Cassandra 1-Second Rollup Table for Real-Time Dashboard | Accepted |
| [002](docs/adr/002-deterministic-location-and-realistic-sensor-simulation.md) | Deterministic Location Dimension and Realistic Sensor Simulation | Accepted |
| [003](docs/adr/003-decoupled-streamlit-operational-dashboard.md) | Decoupled Streamlit Operational Dashboard | Accepted |

## Testing & CI

Unit tests depend only on the Python standard library and run cleanly with either `unittest` or `pytest`:

```sh
python3 -m unittest discover -s tests -v
```

Or with `pytest`:

```sh
pip install pytest
python -m pytest -v
```

Test suites:
- `tests/test_producer.py` — deterministic independent `(type, location)` hashing, payload schema, bounds, baselines, and time variation
- `tests/test_consumer.py` — 1-second/1-hour bucketing, cumulative late-message updates, bucket eviction/cap, and legacy payload fallback
- `tests/test_dashboard.py` — hour-boundary partition queries, naive-UTC normalization, weighted multi-consumer aggregation, and empty-state safety

### CI & Branch Protection

[`.github/workflows/ci.yaml`](.github/workflows/ci.yaml) runs on pushes and pull requests to `main`:
- **`unit-tests`**: runs `pytest` on Python 3.11.
- **`infra-integration`**: boots the Docker Compose stack with `consumer=2`, verifies service health, asserts live ingestion, multi-consumer rollups, location filtering, and `init.cql` idempotency.

`main` is protected by a GitHub branch ruleset requiring pull requests, blocking force pushes, and enforcing `unit-tests`, `infra-integration`, and **GitGuardian Security Checks** before merge.
