"""PostgreSQL integration: auto-create database, tables, universal_kpi_view, and data loaders."""

from __future__ import annotations

import getpass
import os
from typing import Any

import pandas as pd
import psycopg2
from psycopg2 import sql
from psycopg2.extensions import ISOLATION_LEVEL_AUTOCOMMIT
from psycopg2.extras import execute_values


DB_HOST = os.environ.get("PGHOST", "localhost")
DB_PORT = int(os.environ.get("PGPORT", "5432"))
DB_USER = os.environ.get("PGUSER", getpass.getuser())
DB_NAME = os.environ.get("PGDATABASE", "ai_data_governance")


def get_connection(dbname: str = DB_NAME):
    """Return a psycopg2 connection to PostgreSQL using the current macOS user (no password)."""
    return psycopg2.connect(
        host=DB_HOST,
        port=DB_PORT,
        user=DB_USER,
        dbname=dbname,
    )


def ensure_database_exists() -> None:
    """Create ai_data_governance database if it does not already exist."""
    conn = get_connection(dbname="postgres")
    conn.set_isolation_level(ISOLATION_LEVEL_AUTOCOMMIT)
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT 1 FROM pg_database WHERE datname = %s;", (DB_NAME,))
            if cur.fetchone() is None:
                cur.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(DB_NAME)))
    finally:
        conn.close()


def init_schema_and_load(clean_df: pd.DataFrame, audit_df: pd.DataFrame) -> None:
    """Create clean_records, ai_audit_log, and universal_kpi_view, then populate them."""
    ensure_database_exists()

    conn = get_connection(dbname=DB_NAME)
    try:
        with conn:
            with conn.cursor() as cur:
                cur.execute("DROP VIEW IF EXISTS universal_kpi_view;")
                cur.execute("DROP TABLE IF EXISTS clean_records;")
                cur.execute("DROP TABLE IF EXISTS ai_audit_log;")

                cur.execute(
                    """
                    CREATE TABLE clean_records (
                        id SERIAL PRIMARY KEY,
                        source_row_id INTEGER NOT NULL,
                        record_date DATE NOT NULL,
                        entity_name TEXT NOT NULL,
                        segment TEXT NOT NULL,
                        primary_metric DOUBLE PRECISION NOT NULL,
                        profit_or_status TEXT NOT NULL,
                        profit_value DOUBLE PRECISION,
                        margin_pct DOUBLE PRECISION,
                        is_anomaly BOOLEAN NOT NULL DEFAULT FALSE,
                        ingested_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
                    );
                    """
                )

                cur.execute(
                    """
                    CREATE TABLE ai_audit_log (
                        id SERIAL PRIMARY KEY,
                        column_name TEXT NOT NULL,
                        original_value TEXT NOT NULL,
                        cleaned_value TEXT NOT NULL,
                        reason TEXT NOT NULL,
                        logged_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
                    );
                    """
                )

                # Bulk insert clean_records
                clean_tuples = [
                    (
                        int(row.source_row_id),
                        row.record_date,
                        str(row.entity_name),
                        str(row.segment),
                        float(row.primary_metric),
                        str(row.profit_or_status),
                        None if pd.isna(row.profit_value) else float(row.profit_value),
                        None if pd.isna(row.margin_pct) else float(row.margin_pct),
                        bool(row.is_anomaly),
                    )
                    for row in clean_df.itertuples(index=False)
                ]
                execute_values(
                    cur,
                    """
                    INSERT INTO clean_records (
                        source_row_id, record_date, entity_name, segment,
                        primary_metric, profit_or_status, profit_value, margin_pct, is_anomaly
                    ) VALUES %s;
                    """,
                    clean_tuples,
                    page_size=1000,
                )

                # Bulk insert ai_audit_log
                audit_tuples = [
                    (
                        str(row.column_name),
                        str(row.original_value),
                        str(row.cleaned_value),
                        str(row.reason),
                    )
                    for row in audit_df.itertuples(index=False)
                ]
                if audit_tuples:
                    execute_values(
                        cur,
                        """
                        INSERT INTO ai_audit_log (
                            column_name, original_value, cleaned_value, reason
                        ) VALUES %s;
                        """,
                        audit_tuples,
                        page_size=500,
                    )

                # Create universal_kpi_view
                cur.execute(
                    """
                    CREATE VIEW universal_kpi_view AS
                    SELECT
                        id,
                        source_row_id,
                        record_date,
                        DATE_TRUNC('month', record_date)::DATE AS record_month,
                        entity_name,
                        segment,
                        primary_metric,
                        profit_or_status,
                        profit_value,
                        margin_pct,
                        is_anomaly
                    FROM clean_records;
                    """
                )
    finally:
        conn.close()


def fetch_kpi_summary() -> dict[str, Any]:
    """Query aggregate KPIs from universal_kpi_view."""
    conn = get_connection(dbname=DB_NAME)
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT
                    COUNT(*) AS total_records,
                    COUNT(DISTINCT entity_name) AS unique_entities,
                    COUNT(DISTINCT segment) AS unique_segments,
                    MIN(record_date) AS min_date,
                    MAX(record_date) AS max_date,
                    COALESCE(SUM(primary_metric), 0) AS total_primary_metric,
                    COALESCE(AVG(primary_metric), 0) AS avg_primary_metric,
                    COALESCE(SUM(profit_value), 0) AS total_profit,
                    COALESCE(AVG(margin_pct), 0) AS avg_margin_pct,
                    SUM(CASE WHEN is_anomaly THEN 1 ELSE 0 END) AS anomaly_count
                FROM universal_kpi_view;
                """
            )
            row = cur.fetchone()
            cols = [desc[0] for desc in cur.description]
            summary = dict(zip(cols, row))

            cur.execute(
                """
                SELECT segment, COUNT(*) AS records, SUM(primary_metric) AS metric_sum, SUM(profit_value) AS profit_sum
                FROM universal_kpi_view
                GROUP BY segment
                ORDER BY metric_sum DESC
                LIMIT 5;
                """
            )
            summary["top_segments"] = [
                {
                    "segment": r[0],
                    "records": int(r[1]),
                    "metric_sum": round(float(r[2] or 0), 2),
                    "profit_sum": round(float(r[3] or 0), 2),
                }
                for r in cur.fetchall()
            ]

            cur.execute(
                """
                SELECT entity_name, SUM(primary_metric) AS metric_sum, SUM(profit_value) AS profit_sum
                FROM universal_kpi_view
                GROUP BY entity_name
                ORDER BY metric_sum DESC
                LIMIT 5;
                """
            )
            summary["top_entities"] = [
                {
                    "entity_name": r[0],
                    "metric_sum": round(float(r[1] or 0), 2),
                    "profit_sum": round(float(r[2] or 0), 2),
                }
                for r in cur.fetchall()
            ]
            return summary
    finally:
        conn.close()


def fetch_audit_summary() -> dict[str, Any]:
    """Query AI audit log statistics and sample transformations."""
    conn = get_connection(dbname=DB_NAME)
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT COUNT(*) FROM ai_audit_log;")
            total_audit_entries = int(cur.fetchone()[0])

            cur.execute(
                """
                SELECT column_name, COUNT(*)
                FROM ai_audit_log
                GROUP BY column_name
                ORDER BY COUNT(*) DESC;
                """
            )
            by_column = {r[0]: int(r[1]) for r in cur.fetchall()}

            cur.execute(
                """
                SELECT column_name, original_value, cleaned_value, reason
                FROM ai_audit_log
                WHERE column_name = 'entity_name'
                ORDER BY id
                LIMIT 10;
                """
            )
            sample_entity_changes = [
                {
                    "column_name": r[0],
                    "original_value": r[1],
                    "cleaned_value": r[2],
                    "reason": r[3],
                }
                for r in cur.fetchall()
            ]
            return {
                "total_audit_entries": total_audit_entries,
                "by_column": by_column,
                "sample_entity_changes": sample_entity_changes,
            }
    finally:
        conn.close()
