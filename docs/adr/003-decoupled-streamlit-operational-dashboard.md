## ADR 003: Decoupled Streamlit Operational Dashboard

* **Status:** Accepted
* **Date:** 2026-12-27

### Context

Operators need a real-time operational view of the ingested IoT telemetry without coupling visualization dependencies (`streamlit`, `pandas`, `altair`) into the lean `producer`/`consumer` image (`app/Dockerfile`). The UI must auto-refresh smoothly every few seconds without reloading static controls or crashing during Cassandra startup/restarts, and it must query only pre-aggregated data from `iot_data.sensor_metrics_1s`.

### Alternatives Considered

1. **Bundle Streamlit into `app/Dockerfile` and `app/requirements.txt`**: Reuses a single Dockerfile, but bloats the `producer` and every scaled `consumer` container image with UI/charting libraries they never import.
2. **Full-page `time.sleep` + `st.rerun()` loop**: Blocks script execution, resets or flickers controls on every tick, and wastes resources when auto-refresh is paused.
3. **Separate `dashboard/` Docker service using `@st.fragment(run_every=...)` and Altair**: Keeps ingestion containers minimal, isolates UI refreshes to the live data fragment, and serves clear interactive time-series charts over `sensor_metrics_1s` only.

### Decision

Deploy the operational dashboard as a standalone Docker Compose service (`dashboard`, port `8501`) built from `dashboard/Dockerfile` (`python:3.11-slim`):

* **Isolated dependencies**: `dashboard/requirements.txt` pins `streamlit>=1.50,<2`, `cassandra-driver`, `pandas`, and `altair`, keeping `app/requirements.txt` unchanged (`confluent-kafka`, `cassandra-driver`).
* **Pure query/aggregation layer**: `dashboard/metrics_service.py` (stdlib only) encapsulates `ensure_utc` (converting naive UTC `datetime` objects returned by `cassandra-driver` into timezone-aware UTC), `compute_hour_buckets` (handling hour-boundary crossings), `fetch_window_rows`, and `aggregate_metrics` (exact weighted averages, clamped startup ingestion rate, freshness indicator, empty-state safety).
* **Fragment-based real-time refresh**: `dashboard/app.py` keeps the `Location` selectbox and `Auto-refresh` toggle outside the dynamic region and runs the live KPIs and 2×2 Altair chart grid inside `@st.fragment(run_every=refresh_seconds if auto_refresh else None)`.
* **Self-healing Cassandra connection**: Manage `Cluster`, `Session`, and the prepared `SELECT_METRICS_1S_CQL` statement via `@st.cache_resource`; catch query errors, clear the cache, and show a warning banner so the next refresh tick reconnects automatically.
* **Visualization conventions**: Render each sensor type (`temperature`, `humidity`, `voltage`, `pressure`) as a layered Altair chart (`mark_area` min–max band + `mark_line` average trend) with `scale=alt.Scale(zero=False)`, interactive tooltips, and `st.altair_chart(chart, width="stretch")` (avoiding deprecated `use_container_width`). All UI labels, code, and documentation are in English.

### Consequences

* **Positive:** Lean `producer`/`consumer` images; non-blocking partial page refreshes; resilient empty-state and reconnect behavior; unit-testable query/aggregation logic without requiring Cassandra, pandas, or Streamlit on the host.
* **Negative:** Adds one additional container image build (`dashboard`) to the Compose stack and relies on Cassandra's HTTP-free binary port (`9042`) being reachable on `iot_net`.
