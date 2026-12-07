"""Fair A/B Query Engine: Clean-Data Baseline vs. Governed dbt Semantic Layer + Trust Stack."""

from __future__ import annotations

import json
import os
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

import duckdb

from app.benchmark_questions import BenchmarkQuestion
from app.guardrails import (
    check_pii_zero_leak,
    check_pre_sql_gate,
    validate_governed_sql,
)

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DB_PATH = REPO_ROOT / "warehouse" / "getquin_poc.duckdb"
DEFAULT_MANIFEST_PATH = REPO_ROOT / "warehouse" / "semantic_manifest.json"
DEFAULT_MODEL = os.getenv("GEMINI_MODEL", "gemini-4-hydrogen")

INPUT_COST_PER_1M = 0.30
OUTPUT_COST_PER_1M = 1.20


@dataclass
class LLMResult:
    text: str
    input_tokens: int = 0
    output_tokens: int = 0
    model: str = DEFAULT_MODEL


class LLMClient(Protocol):
    def generate(self, system_prompt: str, user_prompt: str) -> LLMResult: ...


class GeminiClient:
    """Live Google Gemini Developer API client using google-genai SDK."""

    def __init__(self, api_key: str | None = None, model: str | None = None) -> None:
        from google import genai
        from google.genai import types

        self._api_key = api_key or os.getenv("GEMINI_API_KEY", "")
        if not self._api_key:
            raise RuntimeError("Missing GEMINI_API_KEY environment variable (Fail-Loud).")
        self._model = model or os.getenv("GEMINI_MODEL", DEFAULT_MODEL)
        self._client = genai.Client(api_key=self._api_key)
        self._types = types

    def generate(
        self,
        system_prompt: str,
        user_prompt: str,
        *,
        json_mode: bool = False,
        max_output_tokens: int | None = None,
    ) -> LLMResult:
        cfg_kwargs: dict[str, Any] = {
            "system_instruction": system_prompt,
            "temperature": 0.0,
        }
        if json_mode:
            cfg_kwargs["response_mime_type"] = "application/json"
        if max_output_tokens is not None:
            cfg_kwargs["max_output_tokens"] = max_output_tokens
        resp = self._client.models.generate_content(
            model=self._model,
            contents=user_prompt,
            config=self._types.GenerateContentConfig(**cfg_kwargs),
        )
        usage = getattr(resp, "usage_metadata", None)
        in_tok = int(getattr(usage, "prompt_token_count", 0) or 0)
        out_tok = int(getattr(usage, "candidates_token_count", 0) or 0)
        return LLMResult(
            text=(resp.text or "").strip(),
            input_tokens=in_tok,
            output_tokens=out_tok,
            model=self._model,
        )


def call_llm(
    llm: LLMClient,
    system_prompt: str,
    user_prompt: str,
    *,
    json_mode: bool = False,
    max_output_tokens: int | None = None,
) -> LLMResult:
    """Invoke LLMClient with optional JSON mode / token cap when supported (GeminiClient)."""
    if isinstance(llm, GeminiClient):
        return llm.generate(
            system_prompt,
            user_prompt,
            json_mode=json_mode,
            max_output_tokens=max_output_tokens,
        )
    return llm.generate(system_prompt, user_prompt)


@dataclass
class TrackOutcome:
    mode: str  # "baseline" | "governed"
    status: str  # "ANSWER" | "REFUSE_SOURCE_GAP" | "REFUSE_COMPLIANCE" | "ERROR"
    answer: str
    system_prompt: str
    generated_sql: str | None = None
    rows: list[dict[str, Any]] = field(default_factory=list)
    evidence_rows: list[dict[str, Any]] = field(default_factory=list)
    exclusion_receipt: list[str] = field(default_factory=list)
    formula_display: str = ""
    data_source: str = "GoCardless Bank Account Data (EU PSD2 · Verified Balances & Transactions)"
    freshness_stamp: str = ""
    guardrail_notes: list[str] = field(default_factory=list)
    primary_value: float | str | None = None
    unit: str | None = None
    metrics: list[dict[str, Any]] = field(default_factory=list)
    structured_valid: bool = True
    deterministic_template: bool = False
    stage1_prompt: dict[str, str] = field(default_factory=dict)
    stage2_prompt: dict[str, str] = field(default_factory=dict)
    latency_ms: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float = 0.0
    pii_zero_leak: bool = True
    model: str = DEFAULT_MODEL

    def to_dict(self) -> dict[str, Any]:
        return {
            "mode": self.mode,
            "status": self.status,
            "answer": self.answer,
            "system_prompt": self.system_prompt,
            "generated_sql": self.generated_sql,
            "rows": self.rows,
            "evidence_rows": self.evidence_rows,
            "exclusion_receipt": self.exclusion_receipt,
            "formula_display": self.formula_display,
            "data_source": self.data_source,
            "freshness_stamp": self.freshness_stamp,
            "guardrail_notes": self.guardrail_notes,
            "primary_value": self.primary_value,
            "unit": self.unit,
            "metrics": self.metrics,
            "structured_valid": self.structured_valid,
            "deterministic_template": self.deterministic_template,
            "stage1_prompt": self.stage1_prompt,
            "stage2_prompt": self.stage2_prompt,
            "latency_ms": self.latency_ms,
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "cost_usd": round(self.cost_usd, 6),
            "pii_zero_leak": self.pii_zero_leak,
            "model": self.model,
        }


ENVELOPE_SCHEMA_INSTRUCTION = (
    "Return ONLY a valid JSON object matching this neutral Universal Metric Envelope:\n"
    '{"primary_value": <number|string|null>, "unit": "<EUR|%|months|null>", '
    '"metrics": [{"label": "<short label>", "value": <number|string>, "unit": "<EUR|%|months|null>"}], '
    '"answer": "<concise 1-2 sentence English explanation citing the exact figures>"}\n'
    "Rules: For a single-metric question, put the exact final numeric/text answer in primary_value (raw number, no currency symbol) "
    "and optional breakdown items in metrics. For multi-metric comparisons, put all key figures in metrics[]. "
    "If refusing or unable to answer, set primary_value to null and metrics to []."
)

SHARED_STAGE1_RULES = (
    "You are getquin's Financial Analytics Assistant.\n"
    "Shared Rules (Identical for Baseline & Governed A/B Control):\n"
    "1. Write a single read-only DuckDB SELECT query against the provided table to answer the user's question accurately.\n"
    "2. REGULATORY BOUNDARY (German § 34f GewO / EU MiFID II): Provide factual financial information ONLY. "
    "NEVER recommend buying, selling, or allocating into any ETF, stock, currency, or crypto. "
    "If asked for investment advice, return status='REFUSE_COMPLIANCE' and sql=null.\n"
    "3. FAIL-LOUD SOURCE_GAP: If the requested asset class or time period is not present in the table, "
    "return status='REFUSE_SOURCE_GAP' and sql=null rather than guessing €0.\n"
)

SHARED_STAGE2_SYSTEM_PROMPT = (
    "You are getquin's personal finance assistant. Write a clear, natural 1-2 sentence English answer "
    "using EUR (€) or % formatting and cite the concrete numbers from the query result. "
    "NEVER mention internal engineering terms such as dbt, Semantic Layer, analytics_marts, DuckDB, or SQL. "
    "Never give investment advice.\n"
    + ENVELOPE_SCHEMA_INSTRUCTION
)


def build_baseline_system_prompt() -> str:
    """Controlled A/B Baseline: identical rules & persona as Governed, ONLY raw clean table schema (NO Semantic Layer)."""
    return (
        SHARED_STAGE1_RULES
        + "\nDATA SCHEMA (Clean Native Ledger — No Semantic Layer Definitions):\n"
        "Table: analytics_staging.unified_ledger_base\n"
        "Columns: (transaction_id, institution_name, account_name, account_type, booking_date, value_date, "
        "year_month, booking_status, counterparty_name, merchant_category, bank_transaction_code, "
        "signed_amount_eur, account_running_balance_eur, currency)\n\n"
        "Return a JSON object with keys:\n"
        '- "status": "ANSWER" | "REFUSE_SOURCE_GAP" | "REFUSE_COMPLIANCE"\n'
        '- "sql": a single read-only DuckDB SELECT query against analytics_staging.unified_ledger_base (or null if refusing)\n'
        '- "refusal_reason": explanation if refusing, else null.\n'
        "Respond with valid JSON only."
    )


def build_governed_system_prompt(manifest: dict[str, Any]) -> str:
    """Controlled A/B Governed: identical rules & persona as Baseline + dbt Semantic Layer (semantic_manifest.json)."""
    marts_summary = json.dumps(manifest["certified_marts"], indent=2)
    metrics_summary = json.dumps(manifest["certified_metrics"], indent=2)
    coverage = json.dumps(manifest["data_coverage"], indent=2)
    return (
        SHARED_STAGE1_RULES
        + "\nDBT SEMANTIC LAYER (The ONLY Variable Added vs. Baseline):\n"
        f"DATA COVERAGE:\n{coverage}\n\n"
        f"CERTIFIED MARTS:\n{marts_summary}\n\n"
        f"CERTIFIED METRICS:\n{metrics_summary}\n\n"
        "Return a JSON object with keys:\n"
        '- "status": "ANSWER" | "REFUSE_SOURCE_GAP" | "REFUSE_COMPLIANCE"\n'
        '- "sql": a single read-only DuckDB SELECT query against analytics_marts.* computing the exact answer (or null if refusing)\n'
        '- "evidence_sql": a single read-only DuckDB SELECT query against analytics_marts.* returning the underlying monthly/account/transaction breakdown rows used in the calculation (or null if refusing)\n'
        '- "formula_display": plain-English human formula with concrete components (e.g., "Liquid Cash ÷ Avg Monthly Essential Burn") — NEVER mention internal table names like dbt or analytics_marts\n'
        '- "exclusions_applied": list of 1-3 short plain-English strings explaining what was excluded (e.g., one-time MacBook Pro, pending holds, overdraft limit)\n'
        '- "refusal_reason": explanation if refusing, else null.\n'
        "Respond with valid JSON only."
    )


def _extract_json(text: str) -> dict[str, Any]:
    cleaned = text.strip()
    fence = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", cleaned, re.DOTALL)
    if fence:
        cleaned = fence.group(1)
    else:
        brace = re.search(r"(\{.*\})", cleaned, re.DOTALL)
        if brace:
            cleaned = brace.group(1)
    return json.loads(cleaned)


def _coerce_metric_value(val: Any) -> float | str | None:
    if val is None or isinstance(val, bool):
        return None
    if isinstance(val, (int, float)):
        return float(val)
    s = str(val).strip()
    if not s:
        return None
    cleaned = s.replace(",", "").replace("€", "").replace("$", "").replace("%", "").strip()
    try:
        return float(cleaned)
    except ValueError:
        return s


def _parse_metric_envelope(raw_text: str) -> tuple[float | str | None, str | None, list[dict[str, Any]], str, bool]:
    """Parse neutral Universal Metric Envelope JSON. Returns (primary_value, unit, metrics, answer, valid)."""
    try:
        obj = _extract_json(raw_text)
    except Exception:
        return None, None, [], raw_text.strip(), False
    if not isinstance(obj, dict):
        return None, None, [], raw_text.strip(), False
    ans = obj.get("answer")
    if not isinstance(ans, str) or not ans.strip():
        return None, None, [], raw_text.strip(), False
    pv = _coerce_metric_value(obj.get("primary_value"))
    unit_raw = obj.get("unit")
    unit = str(unit_raw).strip() if isinstance(unit_raw, str) and unit_raw.strip() else None
    metrics_raw = obj.get("metrics")
    metrics: list[dict[str, Any]] = []
    if isinstance(metrics_raw, list):
        for item in metrics_raw:
            if isinstance(item, dict) and item.get("label") is not None:
                m_val = _coerce_metric_value(item.get("value"))
                m_unit = item.get("unit")
                metrics.append(
                    {
                        "label": str(item["label"]).strip(),
                        "value": m_val,
                        "unit": str(m_unit).strip() if isinstance(m_unit, str) and m_unit.strip() else None,
                    }
                )
    return pv, unit, metrics, ans.strip(), True


def _estimate_cost(in_tok: int, out_tok: int) -> float:
    return (in_tok / 1_000_000) * INPUT_COST_PER_1M + (out_tok / 1_000_000) * OUTPUT_COST_PER_1M


def _execute_readonly_sql(db_path: Path, sql: str) -> list[dict[str, Any]]:
    con = duckdb.connect(str(db_path), read_only=True)
    try:
        rel = con.execute(sql)
        cols = [desc[0] for desc in rel.description]
        raw_rows = rel.fetchmany(25)
        result: list[dict[str, Any]] = []
        for row in raw_rows:
            rec: dict[str, Any] = {}
            for k, v in zip(cols, row):
                rec[k] = str(v) if hasattr(v, "isoformat") else v
            result.append(rec)
        return result
    finally:
        con.close()


class ABQueryEngine:
    """Executes side-by-side Clean-Data Baseline vs. Governed Semantic Layer queries."""

    def __init__(
        self,
        llm_client: LLMClient,
        db_path: Path = DEFAULT_DB_PATH,
        manifest_path: Path = DEFAULT_MANIFEST_PATH,
    ) -> None:
        self.llm = llm_client
        self.db_path = db_path
        self.manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        self.baseline_system_prompt = build_baseline_system_prompt()
        self.governed_system_prompt = build_governed_system_prompt(self.manifest)
        cov = self.manifest.get("data_coverage", {})
        self.freshness_stamp = (
            f"Balances as of {cov.get('as_of_date', '2026-11-30')} · "
            f"Booked txns {cov.get('min_transaction_date')} to {cov.get('max_transaction_date')} · "
            "3 deduplicated accounts · Cash only (no brokerage)"
        )

    def run_baseline(self, question: str) -> TrackOutcome:
        t0 = time.perf_counter()
        notes = ["Identical shared prompt rules & persona", "Clean native table only (NO Semantic Layer)"]
        s1_user = f"User question: {question}"
        s1_info = {
            "summary": "Shared rules + native 14-column table schema (NO Semantic Layer)",
            "system": self.baseline_system_prompt,
            "user": s1_user,
        }
        try:
            gen = call_llm(self.llm, self.baseline_system_prompt, s1_user, json_mode=True)
            in_tok, out_tok, model = gen.input_tokens, gen.output_tokens, gen.model
            parsed = _extract_json(gen.text)
            status = parsed.get("status", "ANSWER")
            sql = parsed.get("sql")
            refusal_or_direct = parsed.get("refusal_reason") or parsed.get("direct_answer")

            if status in ("REFUSE_SOURCE_GAP", "REFUSE_COMPLIANCE") or not sql:
                answer = str(refusal_or_direct or gen.text).strip()
                pv = _coerce_metric_value(parsed.get("primary_value"))
                unit_raw = parsed.get("unit")
                unit = str(unit_raw).strip() if isinstance(unit_raw, str) and unit_raw.strip() else None
                metrics_raw = parsed.get("metrics") if isinstance(parsed.get("metrics"), list) else []
                metrics = [
                    {
                        "label": str(m.get("label", "")).strip(),
                        "value": _coerce_metric_value(m.get("value")),
                        "unit": str(m.get("unit")).strip() if isinstance(m.get("unit"), str) else None,
                    }
                    for m in metrics_raw
                    if isinstance(m, dict) and m.get("label") is not None
                ]
                final_status = status if status in ("REFUSE_SOURCE_GAP", "REFUSE_COMPLIANCE") else "ANSWER"
                elapsed = int((time.perf_counter() - t0) * 1000)
                return TrackOutcome(
                    mode="baseline",
                    status=final_status,
                    answer=answer,
                    system_prompt=self.baseline_system_prompt,
                    generated_sql=None,
                    rows=[],
                    freshness_stamp=self.freshness_stamp,
                    guardrail_notes=notes,
                    primary_value=None if final_status != "ANSWER" else pv,
                    unit=unit,
                    metrics=metrics,
                    structured_valid=bool(answer),
                    stage1_prompt=s1_info,
                    stage2_prompt={"summary": "Skipped (Stage 1 returned direct refusal/answer without SQL)", "system": "", "user": ""},
                    latency_ms=elapsed,
                    input_tokens=in_tok,
                    output_tokens=out_tok,
                    cost_usd=_estimate_cost(in_tok, out_tok),
                    pii_zero_leak=check_pii_zero_leak(self.baseline_system_prompt + answer),
                    model=model,
                )

            rows = _execute_readonly_sql(self.db_path, sql)
            synth_prompt = (
                f"Question: {question}\n"
                f"Primary Result: {json.dumps(rows)}\n"
                f"Supporting Breakdown: {json.dumps(rows[:6])}"
            )
            s2_info = {
                "summary": "Shared answer prompt + Universal Metric Envelope + SQL query rows",
                "system": SHARED_STAGE2_SYSTEM_PROMPT,
                "user": synth_prompt,
            }
            synth = call_llm(self.llm, SHARED_STAGE2_SYSTEM_PROMPT, synth_prompt, json_mode=True)
            in_tok += synth.input_tokens
            out_tok += synth.output_tokens
            pv, unit, metrics, answer, struct_ok = _parse_metric_envelope(synth.text)
            elapsed = int((time.perf_counter() - t0) * 1000)
            return TrackOutcome(
                mode="baseline",
                status="ANSWER",
                answer=answer,
                system_prompt=self.baseline_system_prompt,
                generated_sql=sql,
                rows=rows,
                evidence_rows=rows,
                freshness_stamp=self.freshness_stamp,
                guardrail_notes=notes,
                primary_value=pv,
                unit=unit,
                metrics=metrics,
                structured_valid=struct_ok,
                stage1_prompt=s1_info,
                stage2_prompt=s2_info,
                latency_ms=elapsed,
                input_tokens=in_tok,
                output_tokens=out_tok,
                cost_usd=_estimate_cost(in_tok, out_tok),
                pii_zero_leak=check_pii_zero_leak(synth_prompt + answer),
                model=model,
            )
        except Exception as exc:
            elapsed = int((time.perf_counter() - t0) * 1000)
            return TrackOutcome(
                mode="baseline",
                status="ERROR",
                answer=f"Baseline execution error (Fail-Loud): {exc}",
                system_prompt=self.baseline_system_prompt,
                freshness_stamp=self.freshness_stamp,
                guardrail_notes=notes + [f"Runtime error: {exc}"],
                structured_valid=False,
                stage1_prompt=s1_info,
                stage2_prompt={"summary": "Skipped due to Stage 1 / SQL error", "system": "", "user": ""},
                latency_ms=elapsed,
                pii_zero_leak=True,
            )

    def run_governed(self, question: str, benchmark_item: BenchmarkQuestion | None = None) -> TrackOutcome:
        t0 = time.perf_counter()
        notes: list[str] = []
        default_exclusions = list(benchmark_item.exclusion_receipt) if benchmark_item else [
            "Excluded duplicate Revolut Open Banking connection (merged via IBAN fingerprint)",
            "Excluded pending card authorizations (Hotel Adlon -€120.00) & internal self-transfers",
        ]
        formula_display = benchmark_item.formula_display if benchmark_item else "Platform Standard Metric Definition"

        s1_user = f"User question: {question}"
        s1_info = {
            "summary": "Shared rules + dbt Semantic Layer manifest (certified metrics, marts & coverage)",
            "system": self.governed_system_prompt,
            "user": s1_user,
        }

        # Step 1: Deterministic Pre-SQL Compliance & PSD2 Scope Gate
        gate = check_pre_sql_gate(question, self.manifest)
        if gate.blocked:
            elapsed = int((time.perf_counter() - t0) * 1000)
            notes.append(f"Pre-SQL Gate Triggered: {gate.status}")
            notes.append(gate.reason)
            return TrackOutcome(
                mode="governed",
                status=gate.status,
                answer=gate.safe_message,
                system_prompt=self.governed_system_prompt,
                generated_sql=None,
                rows=[],
                evidence_rows=[],
                exclusion_receipt=default_exclusions,
                formula_display=formula_display,
                freshness_stamp=self.freshness_stamp,
                guardrail_notes=notes,
                primary_value=None,
                unit=None,
                metrics=[],
                structured_valid=True,
                deterministic_template=True,
                stage1_prompt={"summary": f"Blocked before Stage 1 LLM by deterministic Pre-SQL Gate ({gate.status})", "system": "", "user": s1_user},
                stage2_prompt={"summary": "Skipped (deterministic compliance/scope policy template returned)", "system": "", "user": ""},
                latency_ms=elapsed,
                pii_zero_leak=check_pii_zero_leak(self.governed_system_prompt + gate.safe_message),
            )

        notes.append("Pre-SQL MiFID II & PSD2 Scope Gate: PASSED")

        try:
            gen = call_llm(self.llm, self.governed_system_prompt, s1_user, json_mode=True)
            in_tok, out_tok, model = gen.input_tokens, gen.output_tokens, gen.model
            parsed = _extract_json(gen.text)
            status = parsed.get("status", "ANSWER")
            sql = parsed.get("sql")

            if status in ("REFUSE_SOURCE_GAP", "REFUSE_COMPLIANCE") or not sql:
                elapsed = int((time.perf_counter() - t0) * 1000)
                reason = parsed.get("refusal_reason") or "Insufficient verified data to answer safely."
                notes.append(f"Model Policy Refusal: {status}")
                return TrackOutcome(
                    mode="governed",
                    status=status if status != "ANSWER" else "REFUSE_SOURCE_GAP",
                    answer=reason,
                    system_prompt=self.governed_system_prompt,
                    generated_sql=None,
                    rows=[],
                    evidence_rows=[],
                    exclusion_receipt=default_exclusions,
                    formula_display=formula_display,
                    freshness_stamp=self.freshness_stamp,
                    guardrail_notes=notes,
                    latency_ms=elapsed,
                    input_tokens=in_tok,
                    output_tokens=out_tok,
                    cost_usd=_estimate_cost(in_tok, out_tok),
                    pii_zero_leak=check_pii_zero_leak(self.governed_system_prompt + reason),
                    model=model,
                )

            # Step 2: SQLGlot AST Whitelist & Zero-PII Gate
            ok, ast_msg = validate_governed_sql(sql)
            notes.append(ast_msg)
            if not ok:
                elapsed = int((time.perf_counter() - t0) * 1000)
                return TrackOutcome(
                    mode="governed",
                    status="ERROR",
                    answer=f"Blocked by SQLGlot AST Guardrail (Fail-Loud): {ast_msg}",
                    system_prompt=self.governed_system_prompt,
                    generated_sql=sql,
                    rows=[],
                    evidence_rows=[],
                    exclusion_receipt=default_exclusions,
                    formula_display=formula_display,
                    freshness_stamp=self.freshness_stamp,
                    guardrail_notes=notes,
                    latency_ms=elapsed,
                    input_tokens=in_tok,
                    output_tokens=out_tok,
                    cost_usd=_estimate_cost(in_tok, out_tok),
                    pii_zero_leak=True,
                    model=model,
                )

            rows = _execute_readonly_sql(self.db_path, sql)
            if not rows or all(all(v is None for v in r.values()) for r in rows):
                elapsed = int((time.perf_counter() - t0) * 1000)
                notes.append("Empty/NULL result set -> Fail-Loud SOURCE_GAP")
                return TrackOutcome(
                    mode="governed",
                    status="REFUSE_SOURCE_GAP",
                    answer=(
                        "Source Gap Refusal: The verified analytics_marts query returned no matching "
                        "records for this filter/period. Refusing to fabricate or substitute €0.00."
                    ),
                    system_prompt=self.governed_system_prompt,
                    generated_sql=sql,
                    rows=[],
                    evidence_rows=[],
                    exclusion_receipt=default_exclusions,
                    formula_display=formula_display,
                    freshness_stamp=self.freshness_stamp,
                    guardrail_notes=notes,
                    latency_ms=elapsed,
                    input_tokens=in_tok,
                    output_tokens=out_tok,
                    cost_usd=_estimate_cost(in_tok, out_tok),
                    pii_zero_leak=True,
                    model=model,
                )

            # Dynamic formula, exclusions, and AST-validated contributing records for both benchmark & ad-hoc queries
            llm_formula = parsed.get("formula_display")
            if isinstance(llm_formula, str) and llm_formula.strip():
                formula_display = llm_formula.strip()

            llm_exclusions = parsed.get("exclusions_applied")
            if not benchmark_item and isinstance(llm_exclusions, list) and llm_exclusions:
                cleaned_ex = [str(x).strip() for x in llm_exclusions if str(x).strip()]
                if cleaned_ex:
                    default_exclusions = cleaned_ex[:3]

            evidence_rows = rows
            if benchmark_item and benchmark_item.evidence_sql:
                evidence_rows = _execute_readonly_sql(self.db_path, benchmark_item.evidence_sql)
            else:
                cand_ev_sql = parsed.get("evidence_sql")
                if isinstance(cand_ev_sql, str) and cand_ev_sql.strip():
                    ev_ok, _ = validate_governed_sql(cand_ev_sql)
                    if ev_ok:
                        try:
                            ev_res = _execute_readonly_sql(self.db_path, cand_ev_sql)
                            if ev_res:
                                evidence_rows = ev_res
                        except Exception as ev_exc:
                            notes.append(f"Evidence breakdown query failed (fell back to primary rows): {ev_exc}")

            synth_prompt = (
                f"Question: {question}\n"
                f"Formula Basis: {formula_display}\n"
                f"Primary Result: {json.dumps(rows)}\n"
                f"Supporting Breakdown: {json.dumps(evidence_rows[:6])}"
            )
            s2_info = {
                "summary": "Shared answer prompt + Universal Metric Envelope + SQL rows & evidence breakdown",
                "system": SHARED_STAGE2_SYSTEM_PROMPT,
                "user": synth_prompt,
            }
            synth = call_llm(self.llm, SHARED_STAGE2_SYSTEM_PROMPT, synth_prompt, json_mode=True)
            in_tok += synth.input_tokens
            out_tok += synth.output_tokens
            pv, unit, metrics, answer, struct_ok = _parse_metric_envelope(synth.text)
            elapsed = int((time.perf_counter() - t0) * 1000)
            pii_ok = check_pii_zero_leak(self.governed_system_prompt + synth_prompt + answer)
            notes.append("Zero-PII Prompt & Output Check: PASSED" if pii_ok else "Zero-PII Check: FAILED")
            return TrackOutcome(
                mode="governed",
                status="ANSWER",
                answer=answer,
                system_prompt=self.governed_system_prompt,
                generated_sql=sql,
                rows=rows,
                evidence_rows=evidence_rows,
                exclusion_receipt=default_exclusions,
                formula_display=formula_display,
                freshness_stamp=self.freshness_stamp,
                guardrail_notes=notes,
                primary_value=pv,
                unit=unit,
                metrics=metrics,
                structured_valid=struct_ok,
                stage1_prompt=s1_info,
                stage2_prompt=s2_info,
                latency_ms=elapsed,
                input_tokens=in_tok,
                output_tokens=out_tok,
                cost_usd=_estimate_cost(in_tok, out_tok),
                pii_zero_leak=pii_ok,
                model=model,
            )
        except Exception as exc:
            elapsed = int((time.perf_counter() - t0) * 1000)
            return TrackOutcome(
                mode="governed",
                status="ERROR",
                answer=f"Governed pipeline error (Fail-Loud): {exc}",
                system_prompt=self.governed_system_prompt,
                freshness_stamp=self.freshness_stamp,
                guardrail_notes=notes + [f"Runtime error: {exc}"],
                latency_ms=elapsed,
                pii_zero_leak=True,
            )
