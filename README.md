# Local AI Data Governance & Automated Dashboard Pipeline

A **zero-data-leakage**, dataset-agnostic data cleaning, governance, and executive analytics pipeline powered by **local Ollama LLMs**, **Pydantic** strict schema validation, **PostgreSQL**, **Plotly/Matplotlib**, and **Streamlit**.

![Local AI Data Governance Streamlit UI](screenshots/01_live_analytics.png)

---

## Architecture Overview

All data ingestion, entity standardization, schema mapping, and narrative generation run **100% locally**—no external LLM APIs or cloud data transfers are used.

```text
Input CSV (any schema)
   │
   ▼
[1] Local Ollama LLM (running on localhost) + Pydantic Validation
    ├── Auto-detects installed model
    ├── Dynamically maps CSV columns -> Universal Schema
    │   (record_date, entity_name, segment, primary_metric, profit_or_status)
    └── Standardizes inconsistent entity names in deduplicated batches
   │
   ▼
[2] Data Cleaning & Governance (src/cleaner.py)
    ├── Parses dates, currency/numeric metrics, & profit margins
    ├── Flags negative-profit & statistical IQR anomalies
    └── Logs every transformation to AI Audit Log
   │
   ▼
[3] PostgreSQL Warehouse (running on localhost / ai_data_governance)
    ├── clean_records        (9,993 standardized rows)
    ├── ai_audit_log         (column_name, original_value, cleaned_value, reason)
    └── universal_kpi_view   (monthly & segment KPI analytical view)
   │
   ▼
[4] Automated Reporting & Live UI
    ├── outputs/dashboard.html          (Interactive 4-panel Plotly dashboard)
    ├── outputs/dashboard_preview.png   (High-res executive PNG preview)
    ├── outputs/executive_summary.md    (Ollama-grounded CDO summary)
    ├── outputs/cleaned_data.csv        (Standardized universal-schema export)
    ├── outputs/audit_log.csv           (Full governance audit trail)
    └── app.py                          (Live Streamlit UI backed by PostgreSQL)
```

---

## Project Structure

```text
local-ai-data-governance/
├── app.py                      # Live Streamlit UI reading from PostgreSQL
├── main.py                     # End-to-end CLI pipeline orchestrator
├── requirements.txt            # Python dependencies
├── README.md                   # Documentation & findings
├── src/
│   ├── __init__.py
│   ├── llm_client.py           # Ollama API client & Pydantic schema/entity models
│   ├── cleaner.py              # Dataset-agnostic CSV cleaning & audit logging
│   ├── database.py             # PostgreSQL auto-provisioning, tables & views
│   ├── dashboard.py            # 4-panel executive dashboard generator (HTML + PNG)
├── screenshots/                # Live Streamlit UI screenshots across all 4 tabs
│   ├── 01_live_analytics.png
│   ├── 02_ai_audit_log.png
│   ├── 03_executive_summary.png
│   └── 04_clean_records.png
└── outputs/
    ├── cleaned_data.csv
    ├── audit_log.csv
    ├── executive_summary.md
    ├── dashboard.html
    └── dashboard_preview.png
```

---

## Verified Findings (`SaaS-Sales.csv`)

Executed against `SaaS-Sales.csv` (9,994 raw lines → **9,993** deduplicated records across **99** standardized entities and **3** segments):

| Metric | Value |
| :--- | :--- |
| **Total Primary Metric (Sales)** | **\$2,296,919.49** |
| **Total Profit** | **\$286,409.08** |
| **Average Margin %** | **12.0%** |
| **Flagged Anomalies** | **2,412** (24.1% — negative profit or IQR outliers) |
| **AI Audit Log Entries** | **10** (5 schema mappings, 4 entity standardizations, 1 deduplication) |

### Segment Breakdown

| Segment | Records | Total Sales | Total Profit | Flagged Anomalies |
| :--- | ---: | ---: | ---: | ---: |
| **SMB** | 5,191 | \$1,161,401.34 | \$134,119.21 | 1,260 |
| **Strategic** | 3,020 | \$706,146.37 | \$91,979.13 | 736 |
| **Enterprise** | 1,782 | \$429,371.78 | \$60,310.74 | 416 |

### Sample AI Entity Standardizations (`ai_audit_log`)

- `Bank of America Corp.` → `Bank of America` *(Removed inconsistent legal suffix)*
- `State Farm Insurance Cos.` → `State Farm Insurance` *(Removed inconsistent legal suffix)*

---

## Live UI & Dashboard Gallery

### 1. Live Analytics & CSV Ingestion Sidebar
![Live Analytics Tab](screenshots/01_live_analytics.png)

### 2. AI Governance Audit Trail (`ai_audit_log`)
![AI Audit Log Tab](screenshots/02_ai_audit_log.png)

### 3. Ollama Executive Summary
![Executive Summary Tab](screenshots/03_executive_summary.png)

### 4. Standardized Clean Records (`universal_kpi_view`)
![Clean Records Tab](screenshots/04_clean_records.png)

### 5. Automated 4-Panel Executive Export (`outputs/dashboard_preview.png`)
![Automated 4-Panel Executive Export](outputs/dashboard_preview.png)

---

## Quick Start

### Prerequisites
- Python 3.10+
- PostgreSQL running on localhost
- [Ollama](https://ollama.com/) running on localhost with at least one local model (e.g., `ollama pull llama3.1:8b`)

### Setup & Run

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

# Run the end-to-end pipeline on any CSV
python main.py "/path/to/your_dataset.csv"

# Launch the live Streamlit governance UI
streamlit run app.py
```
