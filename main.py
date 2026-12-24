"""End-to-end CLI pipeline: CSV ingestion -> Local Ollama cleaning -> PostgreSQL -> Outputs & Dashboard."""

from __future__ import annotations

import argparse
from pathlib import Path

from src.cleaner import clean_dataset
from src.dashboard import generate_dashboard
from src.database import fetch_audit_summary, fetch_kpi_summary, init_schema_and_load
from src.llm_client import detect_ollama_model, generate_executive_summary


DEFAULT_CSV = str(Path.home() / "Documents" / "SAAS_SALES project" / "SaaS-Sales.csv")


def run_pipeline(csv_path: str, output_dir: str = "outputs") -> None:
    """Execute the complete local AI data governance pipeline."""
    out_path = Path(output_dir)
    out_path.mkdir(parents=True, exist_ok=True)

    print(f"[1/5] Detecting local Ollama model...")
    model = detect_ollama_model()
    print(f"      Using local model: {model}")

    print(f"[2/5] Ingesting & cleaning dataset: {csv_path}")
    result = clean_dataset(csv_path=csv_path, model=model)
    print(f"      Schema mapped: {result.schema_mapping.model_dump()}")
    print(f"      Cleaned records: {len(result.clean_df):,} | Audit log entries: {len(result.audit_df):,}")

    # Export cleaned CSV and audit log CSV
    cleaned_csv_path = out_path / "cleaned_data.csv"
    audit_csv_path = out_path / "audit_log.csv"
    result.clean_df.to_csv(cleaned_csv_path, index=False)
    result.audit_df.to_csv(audit_csv_path, index=False)

    print("[3/5] Loading clean_records, ai_audit_log, and universal_kpi_view into PostgreSQL...")
    init_schema_and_load(result.clean_df, result.audit_df)

    print("[4/5] Querying PostgreSQL KPIs and generating executive_summary.md via Ollama...")
    kpi_summary = fetch_kpi_summary()
    audit_summary = fetch_audit_summary()
    summary_md = generate_executive_summary(
        kpis=kpi_summary,
        audit_stats=audit_summary,
        schema_mapping=result.schema_mapping,
        model=model,
    )
    summary_path = out_path / "executive_summary.md"
    summary_path.write_text(summary_md, encoding="utf-8")

    print("[5/5] Generating 4-panel executive dashboard (HTML + PNG)...")
    html_path, png_path = generate_dashboard(output_dir=out_path)

    print("\nPipeline completed successfully! Generated outputs:")
    for p in (cleaned_csv_path, audit_csv_path, summary_path, html_path, png_path):
        print(f"  - {p}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Local AI Data Governance & Automated Dashboard Pipeline")
    parser.add_argument("csv_path", nargs="?", default=DEFAULT_CSV, help="Path to input CSV file")
    parser.add_argument("--output-dir", default="outputs", help="Directory to write output artifacts")
    args = parser.parse_args()
    run_pipeline(csv_path=args.csv_path, output_dir=args.output_dir)


if __name__ == "__main__":
    main()
