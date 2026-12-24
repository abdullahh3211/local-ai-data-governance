"""Local Ollama LLM client with auto-detection and strict Pydantic validation."""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
from typing import Any

import requests
from pydantic import BaseModel, Field, field_validator


OLLAMA_BASE_URL = os.environ.get("OLLAMA_BASE_URL", "http://localhost:11434")
ENTITY_CACHE_PATH = Path("outputs/.entity_cache.json")

_CANDIDATE_PATTERN = re.compile(
    r"(\b(corp|corporation|inc|incorporated|llc|ltd|limited|co|cos|plc|gmbh|lp|llp|holdings|group)\b\.?"
    r"|\s{2,}|^\s|\s$|[,;]+$)",
    flags=re.IGNORECASE,
)


def _needs_llm_standardization(name: str) -> bool:
    """Return True only if an entity name looks like it may need LLM standardization."""
    if not name or len(name) <= 2:
        return False
    if _CANDIDATE_PATTERN.search(name):
        return True
    if name.isupper() or name.islower():
        return True
    return False


def _load_entity_cache() -> dict[str, dict[str, str]]:
    if ENTITY_CACHE_PATH.exists():
        try:
            return json.loads(ENTITY_CACHE_PATH.read_text(encoding="utf-8"))
        except Exception:
            return {}
    return {}


def _save_entity_cache(cache: dict[str, dict[str, str]]) -> None:
    try:
        ENTITY_CACHE_PATH.parent.mkdir(parents=True, exist_ok=True)
        ENTITY_CACHE_PATH.write_text(json.dumps(cache, indent=2), encoding="utf-8")
    except Exception:
        pass


class UniversalSchemaMapping(BaseModel):
    """Strict schema mapping from arbitrary CSV columns to the universal schema."""

    record_date: str = Field(..., description="Column representing the transaction or record date")
    entity_name: str = Field(..., description="Column representing the customer, company, or primary entity")
    segment: str = Field(..., description="Column representing the business segment, category, or group")
    primary_metric: str = Field(..., description="Column representing the primary numeric metric (e.g., Sales, Revenue)")
    profit_or_status: str = Field(..., description="Column representing profit, margin, or outcome status")
    reasoning: str = Field(default="Mapped by local LLM", description="Brief explanation for the column mapping")

    @field_validator("record_date", "entity_name", "segment", "primary_metric", "profit_or_status")
    @classmethod
    def must_be_non_empty(cls, v: str) -> str:
        cleaned = v.strip()
        if not cleaned:
            raise ValueError("Mapped column name must not be empty")
        return cleaned


class EntityStandardizationItem(BaseModel):
    """Single entity standardization decision."""

    original_value: str
    cleaned_value: str
    reason: str


class EntityStandardizationBatch(BaseModel):
    """Batch of standardized entity mappings."""

    mappings: list[EntityStandardizationItem]


def detect_ollama_model(base_url: str = OLLAMA_BASE_URL) -> str:
    """Auto-detect an installed Ollama model from /api/tags."""
    env_model = os.environ.get("OLLAMA_MODEL")
    resp = requests.get(f"{base_url}/api/tags", timeout=10)
    resp.raise_for_status()
    data = resp.json()
    models = [m.get("name") or m.get("model") for m in data.get("models", []) if m.get("name") or m.get("model")]
    if not models:
        raise RuntimeError("No local Ollama models found at /api/tags. Pull a model first (e.g., ollama pull llama3.1:8b).")

    if env_model and env_model in models:
        return env_model

    # Prefer general-purpose chat/instruct models over code-only models when multiple are installed
    preferred_keywords = ("llama", "mistral", "gemma", "qwen2.5:", "phi")
    for kw in preferred_keywords:
        for m in models:
            if kw in m.lower() and "coder" not in m.lower():
                return m
    return models[0]


def _extract_json_block(raw_text: str) -> dict[str, Any]:
    """Extract and parse JSON from an LLM response."""
    raw_text = raw_text.strip()
    try:
        return json.loads(raw_text)
    except json.JSONDecodeError:
        match = re.search(r"\{.*\}", raw_text, flags=re.DOTALL)
        if not match:
            raise ValueError(f"Could not locate JSON object in LLM response: {raw_text[:200]}")
        return json.loads(match.group(0))


def _ollama_generate(
    prompt: str,
    model: str,
    base_url: str = OLLAMA_BASE_URL,
    json_mode: bool = True,
    temperature: float = 0.0,
    num_predict: int = 1024,
    timeout: int = 120,
) -> str:
    """Call Ollama /api/generate endpoint locally."""
    payload: dict[str, Any] = {
        "model": model,
        "prompt": prompt,
        "stream": False,
        "keep_alive": "10m",
        "options": {"temperature": temperature, "num_predict": num_predict},
    }
    if json_mode:
        payload["format"] = "json"

    resp = requests.post(f"{base_url}/api/generate", json=payload, timeout=timeout)
    resp.raise_for_status()
    return resp.json().get("response", "").strip()


def map_csv_to_universal_schema(
    columns: list[str],
    sample_rows: list[dict[str, Any]],
    model: str,
    base_url: str = OLLAMA_BASE_URL,
) -> UniversalSchemaMapping:
    """Use local Ollama + Pydantic validation to map arbitrary CSV columns to the universal schema."""
    prompt = f"""You are a senior data governance engineer.
Map the following CSV dataset columns onto our universal analytics schema:
- record_date: date or timestamp column
- entity_name: customer, company, organization, or primary entity column
- segment: business segment, category, tier, or region column
- primary_metric: primary numeric revenue/sales/amount metric column
- profit_or_status: profit, net income, margin, or status column

Available CSV columns:
{json.dumps(columns)}

Sample rows (first 3):
{json.dumps(sample_rows[:3], default=str)}

Return ONLY a valid JSON object with exact keys:
"record_date", "entity_name", "segment", "primary_metric", "profit_or_status", "reasoning".
Each mapped value MUST be an exact column name from the Available CSV columns list above."""

    last_error: Exception | None = None
    for attempt in range(3):
        try:
            raw = _ollama_generate(prompt, model=model, base_url=base_url, json_mode=True)
            parsed = _extract_json_block(raw)
            mapping = UniversalSchemaMapping.model_validate(parsed)

            # Verify every mapped column actually exists in the CSV
            col_set = set(columns)
            for field_name in ("record_date", "entity_name", "segment", "primary_metric", "profit_or_status"):
                val = getattr(mapping, field_name)
                if val not in col_set:
                    raise ValueError(f"Mapped column '{val}' for '{field_name}' not in CSV columns: {columns}")
            return mapping
        except Exception as exc:
            last_error = exc
            prompt += f"\n\nPrevious attempt failed validation: {exc}. Return exact column names from {columns}."

    raise RuntimeError(f"Failed to map CSV schema with Ollama after 3 attempts: {last_error}")


def standardize_entities_with_llm(
    unique_entities: list[str],
    model: str,
    base_url: str = OLLAMA_BASE_URL,
    batch_size: int = 60,
) -> list[EntityStandardizationItem]:
    """Standardize candidate entity names in batches using local cache + Ollama + Pydantic."""
    cache = _load_entity_cache()
    results_by_orig: dict[str, EntityStandardizationItem] = {}
    candidates: list[str] = []

    for orig in unique_entities:
        normalized_ws = re.sub(r"\s+", " ", orig.strip())
        if orig in cache:
            cached = cache[orig]
            results_by_orig[orig] = EntityStandardizationItem(
                original_value=orig,
                cleaned_value=cached.get("cleaned_value", normalized_ws),
                reason=cached.get("reason", "Cached LLM standardization"),
            )
        elif _needs_llm_standardization(orig):
            candidates.append(orig)
        else:
            results_by_orig[orig] = EntityStandardizationItem(
                original_value=orig,
                cleaned_value=normalized_ws,
                reason="Already canonical" if normalized_ws == orig else "Normalized whitespace",
            )

    for i in range(0, len(candidates), batch_size):
        batch = candidates[i : i + batch_size]
        prompt = f"""You are a data governance steward standardizing organization and entity names.
Review the input entity names below and ONLY include entities that need standardization:
- Remove inconsistent legal suffixes where appropriate (e.g., "Bank of America Corp." -> "Bank of America", "Coca-Cola Co." -> "Coca-Cola", "AT&T Inc." -> "AT&T", "Walt Disney Co." -> "Walt Disney") unless essential to distinguish the brand.
- Fix stray whitespace, casing, or punctuation inconsistencies.
- OMIT any entity that is already clean and canonical to keep output minimal.

Input entities:
{json.dumps(batch)}

Return ONLY a valid JSON object with key "mappings" containing a list of objects (only for changed entities), each with exact keys:
"original_value", "cleaned_value", "reason"."""

        try:
            raw = _ollama_generate(prompt, model=model, base_url=base_url, json_mode=True, num_predict=512, timeout=180)
            parsed = _extract_json_block(raw)
            validated = EntityStandardizationBatch.model_validate(parsed)

            by_orig = {item.original_value: item for item in validated.mappings}
            for orig in batch:
                if orig in by_orig:
                    item = by_orig[orig]
                    cleaned = item.cleaned_value.strip() or orig.strip()
                    reason = item.reason.strip() or "Standardized by local LLM"
                else:
                    cleaned = re.sub(r"\s+", " ", orig.strip())
                    reason = "Retained canonical name"
                results_by_orig[orig] = EntityStandardizationItem(
                    original_value=orig,
                    cleaned_value=cleaned,
                    reason=reason,
                )
                cache[orig] = {"cleaned_value": cleaned, "reason": reason}
        except Exception:
            for orig in batch:
                cleaned = re.sub(r"\s+", " ", orig.strip())
                results_by_orig[orig] = EntityStandardizationItem(
                    original_value=orig,
                    cleaned_value=cleaned,
                    reason="Deterministic whitespace normalization fallback",
                )

    _save_entity_cache(cache)
    return [results_by_orig[orig] for orig in unique_entities]


def generate_executive_summary(
    kpis: dict[str, Any],
    audit_stats: dict[str, Any],
    schema_mapping: UniversalSchemaMapping,
    model: str,
    base_url: str = OLLAMA_BASE_URL,
) -> str:
    """Generate a grounded Markdown executive summary using local Ollama."""
    prompt = f"""You are a Chief Data Officer writing an executive governance & analytics brief.
Use ONLY the verified metrics below (do not invent any numbers).

Schema Mapping (Auto-detected):
{schema_mapping.model_dump_json(indent=2)}

PostgreSQL KPI Summary:
{json.dumps(kpis, indent=2, default=str)}

AI Governance Audit Log Summary:
{json.dumps(audit_stats, indent=2, default=str)}

Write a clear, concise Markdown report titled "# Executive Data Governance & Analytics Summary" with sections:
1. Executive Overview
2. Key Performance Indicators (cite exact figures from above)
3. Data Governance & AI Standardization Impact (cite exact audit counts and examples)
4. Strategic Recommendations & Anomaly Watchouts"""

    try:
        return _ollama_generate(prompt, model=model, base_url=base_url, json_mode=False, temperature=0.2, num_predict=280, timeout=120)
    except Exception as exc:
        return (
            "# Executive Data Governance & Analytics Summary\n\n"
            f"*Note: Local LLM narrative generation encountered an error ({exc}); displaying verified metrics.*\n\n"
            f"## Key Performance Indicators\n```json\n{json.dumps(kpis, indent=2, default=str)}\n```\n\n"
            f"## Audit Log Summary\n```json\n{json.dumps(audit_stats, indent=2, default=str)}\n```\n"
        )
