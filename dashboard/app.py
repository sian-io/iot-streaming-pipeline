from __future__ import annotations

from datetime import datetime, timezone
import os

import altair as alt
from cassandra.cluster import Cluster
import pandas as pd
import streamlit as st

from dashboard.metrics_service import (
    ALL_LOCATIONS_LABEL,
    DEFAULT_LOCATIONS,
    METRIC_META,
    SELECT_METRICS_1S_CQL,
    SENSOR_TYPES,
    TimePoint,
    aggregate_metrics,
    fetch_window_rows,
)


@st.cache_resource
def get_cassandra_resources(host: str):
    cluster = Cluster(contact_points=[host])
    session = cluster.connect()
    session.set_keyspace("iot_data")
    prepared = session.prepare(SELECT_METRICS_1S_CQL)
    return cluster, session, prepared


def _format_value(value: float | None, unit: str) -> str:
    if value is None:
        return "—"
    if unit == "Pa":
        return f"{value:,.0f} {unit}"
    return f"{value:.2f} {unit}"


def _build_metric_chart(points: list[TimePoint], label: str, unit: str, color: str) -> alt.LayerChart:
    df = pd.DataFrame(
        [
            {
                "timestamp": pt.bucket_ts,
                "avg": pt.avg,
                "min": pt.min,
                "max": pt.max,
                "count": pt.count,
            }
            for pt in points
        ]
    )

    base = alt.Chart(df).encode(
        x=alt.X("timestamp:T", title="Time (UTC)", axis=alt.Axis(format="%H:%M:%S"))
    )

    band = base.mark_area(opacity=0.18, color=color).encode(
        y=alt.Y(
            "min:Q",
            title=f"{label} ({unit})",
            scale=alt.Scale(zero=False),
        ),
        y2="max:Q",
    )

    line = base.mark_line(strokeWidth=2, color=color).encode(
        y=alt.Y("avg:Q", scale=alt.Scale(zero=False)),
        tooltip=[
            alt.Tooltip("timestamp:T", title="Bucket (UTC)", format="%Y-%m-%d %H:%M:%S"),
            alt.Tooltip("avg:Q", title="Average", format=".2f"),
            alt.Tooltip("min:Q", title="Min", format=".2f"),
            alt.Tooltip("max:Q", title="Max", format=".2f"),
            alt.Tooltip("count:Q", title="Readings", format=","),
        ],
    )

    return (band + line).properties(height=280)


def main() -> None:
    st.set_page_config(page_title="IoT Operational Dashboard", layout="wide")
    st.title("IoT Real-Time Operational Dashboard")

    cassandra_host = os.getenv("CASSANDRA_HOST", "cassandra")
    window_minutes = int(os.getenv("DASHBOARD_WINDOW_MINUTES", "5"))
    refresh_seconds = int(os.getenv("DASHBOARD_REFRESH_SECONDS", "2"))

    known_locations = st.session_state.setdefault("known_locations", sorted(DEFAULT_LOCATIONS))
    location_options = [ALL_LOCATIONS_LABEL, *known_locations]

    ctrl_col1, ctrl_col2 = st.columns([3, 1])
    with ctrl_col1:
        selected_location = st.selectbox("Location", options=location_options, index=0)
    with ctrl_col2:
        auto_refresh = st.toggle("Auto-refresh", value=True)

    run_every = refresh_seconds if auto_refresh else None

    @st.fragment(run_every=run_every)
    def render_live_panel() -> None:
        now_utc = datetime.now(timezone.utc)
        try:
            _, session, prepared = get_cassandra_resources(cassandra_host)
            rows = fetch_window_rows(
                session,
                prepared,
                sensor_types=SENSOR_TYPES,
                window_minutes=window_minutes,
                now_utc=now_utc,
            )
        except Exception as exc:
            get_cassandra_resources.clear()
            st.warning(f"Waiting for Cassandra connection at `{cassandra_host}`: {exc}")
            return

        snapshot = aggregate_metrics(
            rows,
            selected_location=selected_location,
            window_seconds=window_minutes * 60,
            now_utc=now_utc,
        )

        if snapshot.available_locations != known_locations:
            st.session_state["known_locations"] = snapshot.available_locations

        freshness_text = (
            f"Last ingested data: {snapshot.seconds_since_last_bucket:.1f}s ago"
            if snapshot.seconds_since_last_bucket is not None
            else "Last ingested data: none"
        )
        st.caption(
            f"Rolling window: last {window_minutes} min | "
            f"Refresh: {f'every {refresh_seconds}s' if auto_refresh else 'paused'} | "
            f"Updated at: {now_utc.strftime('%H:%M:%S UTC')} | "
            f"{freshness_text}"
        )

        if snapshot.total_readings == 0:
            st.info(
                "No rollup readings found in the current window yet. "
                "Verify that the producer and consumer services are running."
            )
            return

        kpi_cols = st.columns(5)
        with kpi_cols[0]:
            st.metric(
                "Ingestion Rate",
                f"{snapshot.ingestion_rate_per_sec:,.1f} msgs/s",
                delta=f"{snapshot.total_readings:,} readings",
                delta_color="off",
            )

        for idx, stype in enumerate(SENSOR_TYPES, start=1):
            meta = METRIC_META[stype]
            kpi = snapshot.per_type_kpis[stype]
            with kpi_cols[idx]:
                st.metric(
                    meta["label"],
                    _format_value(kpi.avg, meta["unit"]),
                )
                st.caption(
                    f"Min {_format_value(kpi.min, meta['unit'])} / "
                    f"Max {_format_value(kpi.max, meta['unit'])}"
                )

        chart_rows = [st.columns(2), st.columns(2)]
        for idx, stype in enumerate(SENSOR_TYPES):
            meta = METRIC_META[stype]
            points = snapshot.timeseries_by_type[stype]
            col = chart_rows[idx // 2][idx % 2]
            with col:
                st.subheader(f"{meta['label']} ({meta['unit']})")
                if not points:
                    st.info(f"No {meta['label'].lower()} readings in window.")
                else:
                    chart = _build_metric_chart(
                        points,
                        label=meta["label"],
                        unit=meta["unit"],
                        color=meta["color"],
                    )
                    st.altair_chart(chart, width="stretch")

    render_live_panel()


if __name__ == "__main__":
    main()
