"""Dataset-agnostic CSV ingestion, LLM-assisted cleaning, and audit log generation."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

import numpy as np
import pandas as pd

from src.llm_client import (
    UniversalSchemaMapping,
    map_csv_to_universal_schema,
    standardize_entities_with_llm,
)


@dataclass
class CleaningResult:
    """Container for cleaned records, audit log entries, and schema mapping."""

    clean_df: pd.DataFrame
    audit_df: pd.DataFrame
    schema_mapping: UniversalSchemaMapping


def _parse_numeric_series(series: pd.Series) -> pd.Series:
    """Coerce currency/formatted numeric strings to float cleanly."""
    if pd.api.types.is_numeric_dtype(series):
        return pd.to_numeric(series, errors="coerce")
    cleaned = (
        series.astype(str)
        .str.replace(r"[\$,\s]", "", regex=True)
        .replace({"": np.nan, "nan": np.nan, "None": np.nan})
    )
    return pd.to_numeric(cleaned, errors="coerce")


def clean_dataset(csv_path: str, model: str) -> CleaningResult:
    """Ingest any CSV, map to universal schema via Ollama, standardize entities, and build audit log."""
    raw_df = pd.read_csv(csv_path, encoding="utf-8-sig")
    raw_df.columns = [str(c).strip() for c in raw_df.columns]

    columns = list(raw_df.columns)
    sample_rows = raw_df.head(3).to_dict(orient="records")

    # 1. Dynamic Schema Mapping via Local Ollama + Pydantic
    schema_mapping = map_csv_to_universal_schema(columns, sample_rows, model=model)

    audit_rows: list[dict[str, Any]] = [
        {
            "column_name": "SCHEMA_MAPPING:record_date",
            "original_value": schema_mapping.record_date,
            "cleaned_value": "record_date",
            "reason": schema_mapping.reasoning,
        },
        {
            "column_name": "SCHEMA_MAPPING:entity_name",
            "original_value": schema_mapping.entity_name,
            "cleaned_value": "entity_name",
            "reason": schema_mapping.reasoning,
        },
        {
            "column_name": "SCHEMA_MAPPING:segment",
            "original_value": schema_mapping.segment,
            "cleaned_value": "segment",
            "reason": schema_mapping.reasoning,
        },
        {
            "column_name": "SCHEMA_MAPPING:primary_metric",
            "original_value": schema_mapping.primary_metric,
            "cleaned_value": "primary_metric",
            "reason": schema_mapping.reasoning,
        },
        {
            "column_name": "SCHEMA_MAPPING:profit_or_status",
            "original_value": schema_mapping.profit_or_status,
            "cleaned_value": "profit_or_status",
            "reason": schema_mapping.reasoning,
        },
    ]

    # 2. Extract and standardize columns into the universal schema
    clean_df = pd.DataFrame()
    clean_df["source_row_id"] = np.arange(1, len(raw_df) + 1)

    parsed_dates = pd.to_datetime(raw_df[schema_mapping.record_date], errors="coerce")
    clean_df["record_date"] = parsed_dates.dt.date

    # Entity standardization via Local Ollama on unique values
    raw_entities = raw_df[schema_mapping.entity_name].fillna("Unknown").astype(str)
    unique_entities = sorted(raw_entities.unique().tolist())
    entity_items = standardize_entities_with_llm(unique_entities, model=model)
    entity_map = {item.original_value: item.cleaned_value for item in entity_items}

    for item in entity_items:
        if item.original_value != item.cleaned_value:
            audit_rows.append(
                {
                    "column_name": "entity_name",
                    "original_value": item.original_value,
                    "cleaned_value": item.cleaned_value,
                    "reason": item.reason,
                }
            )

    clean_df["entity_name"] = raw_entities.map(entity_map).fillna(raw_entities)

    # Segment normalization
    raw_segments = raw_df[schema_mapping.segment].fillna("Unassigned").astype(str)
    clean_segments = raw_segments.str.strip().str.replace(r"\s+", " ", regex=True)
    for orig, cleaned in zip(raw_segments.unique(), clean_segments.unique()):
        if orig != cleaned:
            audit_rows.append(
                {
                    "column_name": "segment",
                    "original_value": orig,
                    "cleaned_value": cleaned,
                    "reason": "Normalized segment whitespace",
                }
            )
    clean_df["segment"] = clean_segments

    # Primary metric
    clean_df["primary_metric"] = _parse_numeric_series(raw_df[schema_mapping.primary_metric]).fillna(0.0)

    # Profit or status (supports both numeric profit and categorical status)
    raw_profit_or_status = raw_df[schema_mapping.profit_or_status]
    numeric_profit = _parse_numeric_series(raw_profit_or_status)
    clean_df["profit_or_status"] = raw_profit_or_status.fillna("Unknown").astype(str).str.strip()
    clean_df["profit_value"] = numeric_profit

    # Compute margin_pct where primary_metric > 0 and profit_value is numeric
    clean_df["margin_pct"] = np.where(
        (clean_df["primary_metric"] != 0) & clean_df["profit_value"].notna(),
        (clean_df["profit_value"] / clean_df["primary_metric"]) * 100.0,
        np.nan,
    )

    # Anomaly detection: negative profit OR statistical IQR outlier on primary_metric
    q1 = clean_df["primary_metric"].quantile(0.25)
    q3 = clean_df["primary_metric"].quantile(0.75)
    iqr = q3 - q1
    upper_fence = q3 + 3.0 * iqr if iqr > 0 else np.inf

    is_negative_profit = clean_df["profit_value"].notna() & (clean_df["profit_value"] < 0)
    is_metric_outlier = clean_df["primary_metric"] > upper_fence
    clean_df["is_anomaly"] = is_negative_profit | is_metric_outlier

    # Drop rows with invalid dates if any
    invalid_dates = int(clean_df["record_date"].isna().sum())
    if invalid_dates > 0:
        audit_rows.append(
            {
                "column_name": "record_date",
                "original_value": f"{invalid_dates} unparseable date rows",
                "cleaned_value": "DROPPED",
                "reason": "Removed rows with invalid or missing record_date",
            }
        )
        clean_df = clean_df.dropna(subset=["record_date"]).reset_index(drop=True)

    # Deduplicate exact duplicate rows if any
    before_dedup = len(clean_df)
    clean_df = clean_df.drop_duplicates(
        subset=["record_date", "entity_name", "segment", "primary_metric", "profit_or_status"]
    ).reset_index(drop=True)
    removed_dupes = before_dedup - len(clean_df)
    if removed_dupes > 0:
        audit_rows.append(
            {
                "column_name": "ALL_COLUMNS",
                "original_value": f"{removed_dupes} duplicate rows",
                "cleaned_value": "DEDUPLICATED",
                "reason": "Removed exact duplicate records across universal schema keys",
            }
        )

    audit_df = pd.DataFrame(audit_rows, columns=["column_name", "original_value", "cleaned_value", "reason"])
    return CleaningResult(clean_df=clean_df, audit_df=audit_df, schema_mapping=schema_mapping)
