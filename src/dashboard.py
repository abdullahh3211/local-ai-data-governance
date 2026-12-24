"""Automated 4-panel executive dashboard builder querying PostgreSQL."""

from __future__ import annotations

from pathlib import Path
import warnings

import matplotlib.pyplot as plt
import matplotlib.ticker as mticker
import pandas as pd
import plotly.graph_objects as go
from plotly.subplots import make_subplots

from src.database import get_connection


def _load_dashboard_frames() -> tuple[pd.DataFrame, pd.DataFrame]:
    """Load universal_kpi_view and ai_audit_log from PostgreSQL."""
    conn = get_connection()
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", UserWarning)
            kpi_df = pd.read_sql("SELECT * FROM universal_kpi_view;", conn)
            audit_df = pd.read_sql("SELECT * FROM ai_audit_log;", conn)
    finally:
        conn.close()

    kpi_df["record_date"] = pd.to_datetime(kpi_df["record_date"])
    kpi_df["record_month"] = pd.to_datetime(kpi_df["record_month"])
    return kpi_df, audit_df


def _render_matplotlib_preview(kpi_df: pd.DataFrame, audit_df: pd.DataFrame, png_path: Path) -> None:
    """Render a crisp 4-panel executive PNG preview using Matplotlib."""
    plt.style.use("seaborn-v0_8-whitegrid")
    fig = plt.figure(figsize=(16, 10), dpi=160, facecolor="#F8FAFC")
    gs = fig.add_gridspec(2, 2, height_ratios=[0.95, 1.35], hspace=0.35, wspace=0.28, top=0.88, bottom=0.07, left=0.12, right=0.95)

    total_metric = float(kpi_df["primary_metric"].sum())
    total_profit = float(kpi_df["profit_value"].sum()) if kpi_df["profit_value"].notna().any() else 0.0
    avg_margin = float(kpi_df["margin_pct"].mean()) if kpi_df["margin_pct"].notna().any() else 0.0
    total_records = len(kpi_df)
    unique_entities = int(kpi_df["entity_name"].nunique())
    anomaly_count = int(kpi_df["is_anomaly"].sum())
    audit_count = len(audit_df)

    fig.suptitle(
        "Local AI Data Governance — Executive Analytics Dashboard",
        fontsize=18,
        fontweight="bold",
        color="#0F172A",
        y=0.96,
    )
    fig.text(
        0.5,
        0.922,
        f"PostgreSQL: ai_data_governance.universal_kpi_view | Records: {total_records:,} | Entities: {unique_entities:,} | AI Audit Events: {audit_count:,}",
        ha="center",
        fontsize=11,
        color="#475569",
    )

    # Panel 1 (Top-Left): Executive KPI Cards
    ax_kpi = fig.add_subplot(gs[0, 0])
    ax_kpi.axis("off")
    ax_kpi.set_title("1. Executive KPI Summary", loc="left", fontsize=13, fontweight="bold", color="#1E293B", pad=10)

    cards = [
        ("Total Primary Metric", f"${total_metric:,.0f}", "#2563EB", 0.02, 0.54),
        ("Total Profit", f"${total_profit:,.0f}", "#059669", 0.52, 0.54),
        ("Avg Margin %", f"{avg_margin:.1f}%", "#7C3AED", 0.02, 0.06),
        ("Flagged Anomalies", f"{anomaly_count:,} ({anomaly_count / max(total_records, 1) * 100:.1f}%)", "#DC2626", 0.52, 0.06),
    ]
    for label, value, color, x0, y0 in cards:
        rect = plt.Rectangle((x0, y0), 0.46, 0.40, transform=ax_kpi.transAxes, facecolor="#FFFFFF", edgecolor="#E2E8F0", linewidth=1.5, zorder=1)
        ax_kpi.add_patch(rect)
        accent = plt.Rectangle((x0, y0), 0.018, 0.40, transform=ax_kpi.transAxes, facecolor=color, edgecolor="none", zorder=2)
        ax_kpi.add_patch(accent)
        ax_kpi.text(x0 + 0.05, y0 + 0.27, label, transform=ax_kpi.transAxes, fontsize=10, color="#64748B", fontweight="semibold", zorder=3)
        ax_kpi.text(x0 + 0.05, y0 + 0.09, value, transform=ax_kpi.transAxes, fontsize=16, color="#0F172A", fontweight="bold", zorder=3)

    # Panel 2 (Top-Right): Time-Series Trend
    ax_ts = fig.add_subplot(gs[0, 1])
    monthly = (
        kpi_df.groupby("record_month", as_index=False)
        .agg(primary_metric=("primary_metric", "sum"), profit_value=("profit_value", "sum"))
        .sort_values("record_month")
    )
    ax_ts.plot(monthly["record_month"], monthly["primary_metric"], color="#2563EB", linewidth=2.2, label="Primary Metric")
    ax_ts.fill_between(monthly["record_month"], monthly["primary_metric"], alpha=0.12, color="#2563EB")
    ax_ts.plot(monthly["record_month"], monthly["profit_value"], color="#059669", linewidth=2.0, linestyle="--", label="Profit")
    ax_ts.set_title("2. Monthly Performance Trend", loc="left", fontsize=13, fontweight="bold", color="#1E293B", pad=10)
    ax_ts.yaxis.set_major_formatter(mticker.StrMethodFormatter("${x:,.0f}"))
    ax_ts.legend(frameon=True, facecolor="#FFFFFF", fontsize=9)
    ax_ts.tick_params(axis="x", rotation=25)

    # Panel 3 (Bottom-Left): Top Entities & Segments Bar Chart
    ax_bar = fig.add_subplot(gs[1, 0])
    top_entities = (
        kpi_df.groupby("entity_name", as_index=False)["primary_metric"]
        .sum()
        .sort_values("primary_metric", ascending=True)
        .tail(10)
    )
    ax_bar.barh(top_entities["entity_name"], top_entities["primary_metric"], color="#3B82F6", edgecolor="#1D4ED8", alpha=0.9)
    ax_bar.set_title("3. Top 10 Standardized Entities (by Primary Metric)", loc="left", fontsize=13, fontweight="bold", color="#1E293B", pad=10)
    ax_bar.xaxis.set_major_formatter(mticker.StrMethodFormatter("${x:,.0f}"))

    # Panel 4 (Bottom-Right): Margin & Anomaly Breakdown by Segment
    ax_anom = fig.add_subplot(gs[1, 1])
    seg_summary = (
        kpi_df.groupby("segment", as_index=False)
        .agg(
            normal_count=("is_anomaly", lambda s: int((~s).sum())),
            anomaly_count=("is_anomaly", lambda s: int(s.sum())),
            avg_margin=("margin_pct", "mean"),
        )
        .sort_values("normal_count", ascending=False)
    )
    x = range(len(seg_summary))
    ax_anom.bar(x, seg_summary["normal_count"], label="Normal Records", color="#10B981", alpha=0.88)
    ax_anom.bar(x, seg_summary["anomaly_count"], bottom=seg_summary["normal_count"], label="Flagged Anomalies", color="#EF4444", alpha=0.9)
    ax_anom.set_xticks(list(x))
    ax_anom.set_xticklabels(seg_summary["segment"], rotation=15)
    ax_anom.set_ylabel("Record Count")
    ax_anom.set_title("4. Segment Margin & Anomaly Breakdown", loc="left", fontsize=13, fontweight="bold", color="#1E293B", pad=10)

    ax_margin = ax_anom.twinx()
    ax_margin.plot(list(x), seg_summary["avg_margin"], color="#7C3AED", marker="o", linewidth=2.2, label="Avg Margin %")
    ax_margin.set_ylabel("Avg Margin (%)", color="#7C3AED")
    ax_margin.grid(False)

    lines1, labels1 = ax_anom.get_legend_handles_labels()
    lines2, labels2 = ax_margin.get_legend_handles_labels()
    ax_anom.legend(lines1 + lines2, labels1 + labels2, loc="upper right", frameon=True, facecolor="#FFFFFF", fontsize=9)

    fig.savefig(png_path, dpi=160)
    plt.close(fig)


def generate_dashboard(output_dir: str | Path = "outputs") -> tuple[Path, Path]:
    """Query PostgreSQL and export both outputs/dashboard.html and outputs/dashboard_preview.png."""
    out_path = Path(output_dir)
    out_path.mkdir(parents=True, exist_ok=True)
    html_path = out_path / "dashboard.html"
    png_path = out_path / "dashboard_preview.png"

    kpi_df, audit_df = _load_dashboard_frames()

    total_metric = float(kpi_df["primary_metric"].sum())
    total_profit = float(kpi_df["profit_value"].sum()) if kpi_df["profit_value"].notna().any() else 0.0
    avg_margin = float(kpi_df["margin_pct"].mean()) if kpi_df["margin_pct"].notna().any() else 0.0
    anomaly_count = int(kpi_df["is_anomaly"].sum())

    monthly = (
        kpi_df.groupby("record_month", as_index=False)
        .agg(primary_metric=("primary_metric", "sum"), profit_value=("profit_value", "sum"))
        .sort_values("record_month")
    )
    top_entities = (
        kpi_df.groupby("entity_name", as_index=False)["primary_metric"]
        .sum()
        .sort_values("primary_metric", ascending=True)
        .tail(10)
    )
    seg_summary = (
        kpi_df.groupby("segment", as_index=False)
        .agg(
            normal_count=("is_anomaly", lambda s: int((~s).sum())),
            anomaly_count=("is_anomaly", lambda s: int(s.sum())),
            avg_margin=("margin_pct", "mean"),
        )
        .sort_values("normal_count", ascending=False)
    )

    fig = make_subplots(
        rows=2,
        cols=2,
        subplot_titles=(
            "1. Executive KPIs (Primary Metric & Profit)",
            "2. Monthly Performance Trend",
            "3. Top 10 Standardized Entities",
            "4. Segment Anomaly & Margin Breakdown",
        ),
        specs=[
            [{"type": "indicator"}, {"type": "xy"}],
            [{"type": "xy"}, {"type": "xy", "secondary_y": True}],
        ],
        vertical_spacing=0.14,
        horizontal_spacing=0.10,
    )

    fig.add_trace(
        go.Indicator(
            mode="number+delta",
            value=total_metric,
            number={"prefix": "$", "valueformat": ",.0f"},
            title={"text": f"Total Metric | Profit: ${total_profit:,.0f}<br>Avg Margin: {avg_margin:.1f}% | Anomalies: {anomaly_count:,}"},
        ),
        row=1,
        col=1,
    )

    fig.add_trace(
        go.Scatter(
            x=monthly["record_month"],
            y=monthly["primary_metric"],
            mode="lines+markers",
            name="Primary Metric",
            line={"color": "#2563EB", "width": 2.5},
        ),
        row=1,
        col=2,
    )
    fig.add_trace(
        go.Scatter(
            x=monthly["record_month"],
            y=monthly["profit_value"],
            mode="lines",
            name="Profit",
            line={"color": "#059669", "width": 2, "dash": "dash"},
        ),
        row=1,
        col=2,
    )

    fig.add_trace(
        go.Bar(
            x=top_entities["primary_metric"],
            y=top_entities["entity_name"],
            orientation="h",
            name="Entity Metric",
            marker_color="#3B82F6",
        ),
        row=2,
        col=1,
    )

    fig.add_trace(
        go.Bar(
            x=seg_summary["segment"],
            y=seg_summary["normal_count"],
            name="Normal Records",
            marker_color="#10B981",
        ),
        row=2,
        col=2,
        secondary_y=False,
    )
    fig.add_trace(
        go.Bar(
            x=seg_summary["segment"],
            y=seg_summary["anomaly_count"],
            name="Flagged Anomalies",
            marker_color="#EF4444",
        ),
        row=2,
        col=2,
        secondary_y=False,
    )
    fig.add_trace(
        go.Scatter(
            x=seg_summary["segment"],
            y=seg_summary["avg_margin"],
            mode="lines+markers",
            name="Avg Margin %",
            line={"color": "#7C3AED", "width": 2.5},
        ),
        row=2,
        col=2,
        secondary_y=True,
    )

    fig.update_layout(
        title_text="Local AI Data Governance — Executive Dashboard",
        barmode="stack",
        template="plotly_white",
        height=880,
        showlegend=True,
    )
    fig.write_html(str(html_path), include_plotlyjs="cdn")

    # Render clean high-res PNG preview
    _render_matplotlib_preview(kpi_df, audit_df, png_path)
    return html_path, png_path
