"""Streamlit live governance & analytics UI reading directly from PostgreSQL."""

from __future__ import annotations

from pathlib import Path
import tempfile
import warnings

import pandas as pd
import plotly.express as px
import streamlit as st

from main import run_pipeline
from src.database import get_connection


st.set_page_config(
    page_title="Local AI Data Governance",
    page_icon="🛡️",
    layout="wide",
)


@st.cache_data(ttl=30)
def load_live_data() -> tuple[pd.DataFrame, pd.DataFrame]:
    """Query universal_kpi_view and ai_audit_log live from PostgreSQL."""
    conn = get_connection()
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", UserWarning)
            kpi_df = pd.read_sql("SELECT * FROM universal_kpi_view;", conn)
            audit_df = pd.read_sql("SELECT * FROM ai_audit_log ORDER BY id;", conn)
    finally:
        conn.close()

    kpi_df["record_date"] = pd.to_datetime(kpi_df["record_date"])
    kpi_df["record_month"] = pd.to_datetime(kpi_df["record_month"])
    return kpi_df, audit_df


def _render_ingest_sidebar() -> None:
    """Allow users to upload any CSV or point to a local CSV path and run the pipeline."""
    st.sidebar.header("📂 Ingest New CSV")
    uploaded_file = st.sidebar.file_uploader("Upload a CSV dataset", type=["csv"])
    custom_path = st.sidebar.text_input(
        "Or enter local CSV path",
        value="",
        placeholder="/path/to/dataset.csv",
    )

    if st.sidebar.button("🚀 Run AI Governance Pipeline", use_container_width=True):
        target_path: str | None = None
        temp_file_path: Path | None = None

        if uploaded_file is not None:
            with tempfile.NamedTemporaryFile(delete=False, suffix=".csv") as tmp:
                tmp.write(uploaded_file.getbuffer())
                temp_file_path = Path(tmp.name)
            target_path = str(temp_file_path)
        elif custom_path.strip():
            candidate = Path(custom_path.strip()).expanduser()
            if not candidate.exists():
                st.sidebar.error(f"File not found: {candidate}")
                return
            target_path = str(candidate)
        else:
            st.sidebar.warning("Upload a CSV file or enter a valid local CSV path first.")
            return

        try:
            with st.spinner("Running local Ollama mapping, entity cleaning & PostgreSQL load..."):
                run_pipeline(csv_path=target_path, output_dir="outputs")
            st.cache_data.clear()
            st.sidebar.success("Pipeline complete! Dashboard refreshed from PostgreSQL.")
            st.rerun()
        except Exception as exc:
            st.sidebar.error(f"Pipeline failed: {exc}")
        finally:
            if temp_file_path and temp_file_path.exists():
                temp_file_path.unlink(missing_ok=True)


def main() -> None:
    st.title("🛡️ Local AI Data Governance & Analytics")
    st.caption("Zero-data-leakage pipeline: Local Ollama LLM + PostgreSQL (`ai_data_governance`) + Live Dashboard")

    _render_ingest_sidebar()
    st.sidebar.divider()

    try:
        kpi_df, audit_df = load_live_data()
    except Exception as exc:
        st.error(f"Could not connect to PostgreSQL `ai_data_governance`: {exc}")
        st.info("Upload a CSV in the sidebar or run `python main.py` to populate the database.")
        return

    # Sidebar filters
    st.sidebar.header("🔍 Filters")
    segments = sorted(kpi_df["segment"].unique().tolist())
    selected_segments = st.sidebar.multiselect("Segment", segments, default=segments)

    entities = sorted(kpi_df["entity_name"].unique().tolist())
    selected_entities = st.sidebar.multiselect("Entity (optional)", entities, default=[])

    anomaly_filter = st.sidebar.radio("Anomaly Filter", ["All Records", "Anomalies Only", "Normal Only"])

    filtered = kpi_df[kpi_df["segment"].isin(selected_segments)]
    if selected_entities:
        filtered = filtered[filtered["entity_name"].isin(selected_entities)]
    if anomaly_filter == "Anomalies Only":
        filtered = filtered[filtered["is_anomaly"]]
    elif anomaly_filter == "Normal Only":
        filtered = filtered[~filtered["is_anomaly"]]

    # Top KPIs
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Total Primary Metric", f"{filtered['primary_metric'].sum():,.2f}")
    profit_sum = filtered["profit_value"].sum() if filtered["profit_value"].notna().any() else 0.0
    c2.metric("Total Profit / Numeric", f"{profit_sum:,.2f}")
    avg_margin = filtered["margin_pct"].mean() if filtered["margin_pct"].notna().any() else 0.0
    c3.metric("Avg Margin %", f"{avg_margin:.2f}%")
    c4.metric("Flagged Anomalies", f"{int(filtered['is_anomaly'].sum()):,} / {len(filtered):,}")

    tab_dash, tab_preview, tab_audit, tab_summary, tab_data = st.tabs(
        ["📊 Live Analytics", "🖼️ Dashboard Preview", "🧾 AI Audit Log", "📝 Executive Summary", "🗄️ Clean Records"]
    )

    with tab_dash:
        col_left, col_right = st.columns(2)
        with col_left:
            monthly = (
                filtered.groupby("record_month", as_index=False)
                .agg(primary_metric=("primary_metric", "sum"), profit_value=("profit_value", "sum"))
                .sort_values("record_month")
            )
            fig_ts = px.line(
                monthly,
                x="record_month",
                y=["primary_metric", "profit_value"],
                title="Monthly Trend (Primary Metric vs. Profit)",
            )
            st.plotly_chart(fig_ts, use_container_width=True)

        with col_right:
            top_ent = (
                filtered.groupby("entity_name", as_index=False)["primary_metric"]
                .sum()
                .sort_values("primary_metric", ascending=False)
                .head(10)
            )
            fig_ent = px.bar(
                top_ent,
                x="primary_metric",
                y="entity_name",
                orientation="h",
                title="Top 10 Standardized Entities",
            )
            fig_ent.update_layout(yaxis={"categoryorder": "total ascending"})
            st.plotly_chart(fig_ent, use_container_width=True)

        seg_agg = (
            filtered.groupby(["segment", "is_anomaly"], as_index=False)
            .agg(records=("id", "count"), primary_metric=("primary_metric", "sum"))
        )
        fig_seg = px.bar(
            seg_agg,
            x="segment",
            y="records",
            color="is_anomaly",
            title="Segment Record & Anomaly Breakdown",
        )
        st.plotly_chart(fig_seg, use_container_width=True)

    with tab_preview:
        st.subheader("Automated 4-Panel Executive Dashboard Preview")
        preview_path = Path("outputs/dashboard_preview.png")
        html_path = Path("outputs/dashboard.html")
        if preview_path.exists():
            st.image(str(preview_path), use_container_width=True)
            dl1, dl2 = st.columns(2)
            dl1.download_button(
                "⬇️ Download PNG Preview",
                data=preview_path.read_bytes(),
                file_name="dashboard_preview.png",
                mime="image/png",
            )
            if html_path.exists():
                dl2.download_button(
                    "⬇️ Download Interactive HTML",
                    data=html_path.read_bytes(),
                    file_name="dashboard.html",
                    mime="text/html",
                )
        else:
            st.warning("`outputs/dashboard_preview.png` not found. Run the pipeline to generate it.")

    with tab_audit:
        st.subheader("AI Governance Audit Trail (`ai_audit_log`)")
        st.dataframe(audit_df, use_container_width=True)

    with tab_summary:
        summary_path = Path("outputs/executive_summary.md")
        if summary_path.exists():
            st.markdown(summary_path.read_text(encoding="utf-8"))
        else:
            st.warning("`outputs/executive_summary.md` not found. Run the pipeline to generate it.")

    with tab_data:
        st.subheader("Standardized Records (`universal_kpi_view`)")
        st.dataframe(filtered.head(500), use_container_width=True)


if __name__ == "__main__":
    main()
