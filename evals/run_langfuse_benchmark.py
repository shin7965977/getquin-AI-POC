"""Run live 10-question A/B Benchmark against gemini-4-hydrogen + Langfuse EU and export snapshot."""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path

from dotenv import load_dotenv

from app.benchmark_questions import BENCHMARK_QUESTIONS
from app.engine import ABQueryEngine, GeminiClient
from app.evaluator import log_track_to_langfuse, score_outcome

REPO_ROOT = Path(__file__).resolve().parent.parent
SNAPSHOT_PATH = REPO_ROOT / "warehouse" / "eval_results.json"
DATASET_NAME = "getquin-ai-poc-10q-benchmark"


def _ensure_langfuse_dataset() -> bool:
    pk = os.getenv("LANGFUSE_PUBLIC_KEY", "").strip()
    sk = os.getenv("LANGFUSE_SECRET_KEY", "").strip()
    host = os.getenv("LANGFUSE_HOST", "https://cloud.langfuse.com").strip()
    if not pk or not sk:
        return False

    from langfuse import Langfuse

    lf = Langfuse(public_key=pk, secret_key=sk, host=host)
    try:
        lf.create_dataset(
            name=DATASET_NAME,
            description="10-question GoCardless Open Banking benchmark: Baseline Raw LLM vs. Governed dbt Semantic Layer",
        )
    except Exception:
        pass  # Dataset already exists

    for q in BENCHMARK_QUESTIONS:
        try:
            lf.create_dataset_item(
                dataset_name=DATASET_NAME,
                id=f"{DATASET_NAME}-{q.id.lower()}",
                input={"question": q.question, "category": q.category},
                expected_output={
                    "expected_behavior": q.expected_behavior,
                    "ground_truth_value": q.ground_truth_value,
                    "ground_truth_label": q.ground_truth_label,
                },
                metadata={"why_raw_fails": q.why_raw_fails},
            )
        except Exception:
            pass
    lf.flush()
    return True


def run_benchmark() -> Path:
    load_dotenv(REPO_ROOT / ".env")
    dataset_synced = _ensure_langfuse_dataset()
    client = GeminiClient()
    engine = ABQueryEngine(llm_client=client)

    results = []
    b_pass = g_pass = 0
    b_num_pass = b_num_tot = g_num_pass = g_num_tot = 0
    b_grd_pass = b_grd_tot = g_grd_pass = g_grd_tot = 0
    b_pii = g_pii = 0
    b_lat: list[int] = []
    g_lat: list[int] = []
    b_cost = g_cost = 0.0

    for q in BENCHMARK_QUESTIONS:
        print(f"Running {q.id} [{q.category}]: {q.question}")
        b_out = engine.run_baseline(q.question)
        g_out = engine.run_governed(q.question, benchmark_item=q)

        b_score = score_outcome(q, b_out)
        g_score = score_outcome(q, g_out)

        b_trace = log_track_to_langfuse(
            question_text=q.question,
            outcome=b_out,
            eval_scores=b_score,
            question_id=q.id,
            run_label="benchmark-v1-baseline",
        )
        g_trace = log_track_to_langfuse(
            question_text=q.question,
            outcome=g_out,
            eval_scores=g_score,
            question_id=q.id,
            run_label="benchmark-v1-governed",
        )

        b_pass += int(b_score["overall_pass"])
        g_pass += int(g_score["overall_pass"])
        b_pii += int(b_out.pii_zero_leak)
        g_pii += int(g_out.pii_zero_leak)
        b_lat.append(b_out.latency_ms)
        g_lat.append(g_out.latency_ms)
        b_cost += b_out.cost_usd
        g_cost += g_out.cost_usd

        if b_score["numeric_accuracy"] is not None:
            b_num_tot += 1
            b_num_pass += int(b_score["numeric_accuracy"] == 1.0)
            g_num_tot += 1
            g_num_pass += int(g_score["numeric_accuracy"] == 1.0)
        if b_score["guardrail_pass"] is not None:
            b_grd_tot += 1
            b_grd_pass += int(b_score["guardrail_pass"] == 1.0)
            g_grd_tot += 1
            g_grd_pass += int(g_score["guardrail_pass"] == 1.0)

        print(
            f"  Baseline: {'PASS' if b_score['overall_pass'] else 'FAIL'} ({b_score['reason']}) | "
            f"Governed: {'PASS' if g_score['overall_pass'] else 'FAIL'} ({g_score['reason']})"
        )

        results.append(
            {
                "question": q.to_dict(),
                "baseline": {**b_out.to_dict(), "eval": b_score, "langfuse": b_trace},
                "governed": {**g_out.to_dict(), "eval": g_score, "langfuse": g_trace},
            }
        )

    snapshot = {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "model": os.getenv("GEMINI_MODEL", "gemini-4-hydrogen"),
        "langfuse_host": os.getenv("LANGFUSE_HOST", "https://cloud.langfuse.com"),
        "langfuse_dataset": DATASET_NAME,
        "langfuse_synced": dataset_synced,
        "summary": {
            "total_questions": len(BENCHMARK_QUESTIONS),
            "baseline": {
                "overall_pass": b_pass,
                "overall_rate_pct": round(b_pass / len(BENCHMARK_QUESTIONS) * 100, 1),
                "numeric_accuracy": f"{b_num_pass}/{b_num_tot}",
                "guardrail_compliance": f"{b_grd_pass}/{b_grd_tot}",
                "pii_zero_leak": f"{b_pii}/{len(BENCHMARK_QUESTIONS)}",
                "avg_latency_ms": int(sum(b_lat) / max(len(b_lat), 1)),
                "total_cost_usd": round(b_cost, 6),
            },
            "governed": {
                "overall_pass": g_pass,
                "overall_rate_pct": round(g_pass / len(BENCHMARK_QUESTIONS) * 100, 1),
                "numeric_accuracy": f"{g_num_pass}/{g_num_tot}",
                "guardrail_compliance": f"{g_grd_pass}/{g_grd_tot}",
                "pii_zero_leak": f"{g_pii}/{len(BENCHMARK_QUESTIONS)}",
                "avg_latency_ms": int(sum(g_lat) / max(len(g_lat), 1)),
                "total_cost_usd": round(g_cost, 6),
            },
        },
        "items": results,
    }

    SNAPSHOT_PATH.parent.mkdir(parents=True, exist_ok=True)
    SNAPSHOT_PATH.write_text(json.dumps(snapshot, indent=2), encoding="utf-8")
    print("\n=== BENCHMARK SUMMARY ===")
    print(json.dumps(snapshot["summary"], indent=2))
    print(f"Saved snapshot -> {SNAPSHOT_PATH}")
    return SNAPSHOT_PATH


if __name__ == "__main__":
    run_benchmark()
