"""
Automated Prompt Evaluation & Version Comparison Script for T&C Buster.

Evaluates all test cases in `test-data/sample_policies.json` (6 Normal, 3 Edge, 1 Invalid)
against explicit rubric criteria:
  1. Validity Detection Accuracy (rejecting non-policy inputs cleanly)
  2. Structured JSON Schema Compliance
  3. Verbatim Quote Grounding Rate (`exact_quote_ratio`)
  4. Expected Risk Category Recall & Non-Hallucination on benign inputs

Usage:
  python code/evaluate_prompts.py --mode offline --write-report
  python code/evaluate_prompts.py --mode openai --compare-versions --write-report
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from dotenv import load_dotenv

from code.prompt_chain import (
    PROMPTS_DIR,
    _call_llm,
    _extract_json_payload,
    load_prompt_blocks,
    resolve_llm_config,
    run_prompt_chain,
    verify_quotes_against_source,
)

PROJECT_ROOT = Path(__file__).resolve().parent.parent
SAMPLES_PATH = PROJECT_ROOT / "test-data" / "sample_policies.json"
DEFAULT_JSON_REPORT = PROJECT_ROOT / "test-data" / "evaluation_summary.json"
DEFAULT_MD_REPORT = PROJECT_ROOT / "docs" / "evaluation_results.md"


def score_case_result(case: dict[str, Any], result: dict[str, Any]) -> dict[str, Any]:
    """Compute deterministic rubric metrics for one test case output."""
    expected_valid = bool(case.get("expected_valid", True))
    predicted_valid = bool(result.get("is_valid_policy", True))
    validity_match = predicted_valid == expected_valid

    required_keys = ("summary", "key_obligations", "risk_flags", "questions_to_consider", "disclaimer")
    schema_compliant = (
        all(k in result for k in required_keys)
        and isinstance(result.get("summary"), str)
        and isinstance(result.get("key_obligations"), list)
        and isinstance(result.get("risk_flags"), list)
        and isinstance(result.get("questions_to_consider"), list)
    )

    flags = result.get("risk_flags") or []
    verified_flags, exact_quote_ratio = verify_quotes_against_source(case["policy_text"], flags)
    detected_categories = {str(f.get("category", "")).strip() for f in verified_flags}

    expected_cats = set(case.get("expected_risk_categories") or [])
    if not expected_valid:
        non_hallucination = len(verified_flags) == 0
        category_recall = 1.0 if non_hallucination else 0.0
    elif not expected_cats:
        # Benign/minimal case: should not hallucinate High-severity flags
        high_or_med = [f for f in verified_flags if f.get("severity") in ("High", "Medium")]
        non_hallucination = len(high_or_med) == 0
        category_recall = 1.0 if non_hallucination else 0.0
    else:
        matched = len(expected_cats & detected_categories)
        category_recall = round(matched / len(expected_cats), 2)
        non_hallucination = True

    passed = (
        validity_match
        and schema_compliant
        and (exact_quote_ratio >= 0.8 or len(verified_flags) == 0)
        and category_recall >= 0.5
        and non_hallucination
    )

    return {
        "id": case["id"],
        "type": case["type"],
        "title": case["title"],
        "validity_match": validity_match,
        "schema_compliant": schema_compliant,
        "flags_count": len(verified_flags),
        "exact_quote_ratio": exact_quote_ratio,
        "expected_categories": sorted(expected_cats),
        "detected_categories": sorted(detected_categories),
        "category_recall": category_recall,
        "non_hallucination": non_hallucination,
        "passed": passed,
    }


def _run_v1_llm(policy_text: str, cfg: dict[str, str]) -> dict[str, Any]:
    """Run Milestone 1 baseline prompt (v1) for A/B comparison."""
    blocks = load_prompt_blocks(PROMPTS_DIR / "v1" / "baseline_prompt.md")
    prompt = blocks["prompt text"].replace("{policy_text}", policy_text)
    raw = _call_llm(
        provider=cfg["provider"],
        system_prompt="Follow the instructions carefully.",
        user_prompt=prompt,
        temperature=0.3,
        api_key=cfg["api_key"],
        base_url=cfg["base_url"],
        model=cfg["model"],
        expect_json=False,
    )
    return {
        "raw_length": len(raw),
        "is_valid_json": False,
        "raw_preview": raw[:200],
    }


def _run_v2_llm(policy_text: str, cfg: dict[str, str]) -> dict[str, Any]:
    """Run intermediate single-pass structured JSON prompt (v2) for A/B comparison."""
    blocks = load_prompt_blocks(PROMPTS_DIR / "v2" / "structured_prompt.md")
    user_prompt = blocks["user prompt template"].replace("{policy_text}", policy_text)
    raw = _call_llm(
        provider=cfg["provider"],
        system_prompt=blocks["system prompt"],
        user_prompt=user_prompt,
        temperature=0.2,
        api_key=cfg["api_key"],
        base_url=cfg["base_url"],
        model=cfg["model"],
        expect_json=True,
    )
    parsed = _extract_json_payload(raw)
    flags = parsed.get("risk_flags") or []
    _, quote_ratio = verify_quotes_against_source(policy_text, flags)
    return {
        "is_valid_json": True,
        "flags_count": len(flags),
        "exact_quote_ratio": quote_ratio,
    }


def run_evaluation(
    *,
    mode: str = "offline",
    provider: str | None = None,
    compare_versions: bool = False,
    model: str | None = None,
) -> dict[str, Any]:
    """Evaluate all benchmark test cases and return aggregate metrics."""
    samples: list[dict[str, Any]] = json.loads(SAMPLES_PATH.read_text(encoding="utf-8"))
    effective_provider = "gemini" if mode == "gemini" else provider
    cfg = resolve_llm_config(provider=effective_provider, model=model)
    is_live = mode in ("openai", "gemini", "live")

    if is_live and not cfg["api_key"]:
        raise RuntimeError("GEMINI_API_KEY or OPENAI_API_KEY is required when running live evaluation.")

    case_rows: list[dict[str, Any]] = []
    for case in samples:
        output = run_prompt_chain(
            case["policy_text"],
            mode=mode,
            provider=cfg["provider"] if is_live else None,
            model=cfg["model"] if is_live else None,
        )
        scored = score_case_result(case, output["result"])
        if compare_versions and is_live:
            scored["v1_baseline"] = _run_v1_llm(case["policy_text"], cfg)
            scored["v2_single_pass"] = _run_v2_llm(case["policy_text"], cfg)
        case_rows.append(scored)

    total = len(case_rows)
    passed_count = sum(1 for r in case_rows if r["passed"])
    avg_quote_ratio = round(sum(r["exact_quote_ratio"] for r in case_rows) / total, 2) if total else 0.0
    avg_recall = round(sum(r["category_recall"] for r in case_rows) / total, 2) if total else 0.0
    validity_acc = round(sum(1 for r in case_rows if r["validity_match"]) / total, 2) if total else 0.0

    return {
        "mode": mode,
        "provider": cfg["provider"] if is_live else "offline",
        "model": cfg["model"] if is_live else "deterministic-3stage-fallback",
        "total_cases": total,
        "passed_cases": passed_count,
        "failed_cases": total - passed_count,
        "validity_accuracy": validity_acc,
        "avg_exact_quote_ratio": avg_quote_ratio,
        "avg_category_recall": avg_recall,
        "cases": case_rows,
    }


def format_markdown_report(summary: dict[str, Any]) -> str:
    """Format evaluation metrics into a milestone-ready Markdown table."""
    lines = [
        "# Prompt Evaluation Results — T&C Buster (C18)",
        "",
        f"- **Evaluation Mode:** `{summary['mode']}` (`{summary['model']}`)",
        f"- **Total Test Cases:** `{summary['total_cases']}`",
        f"- **Overall Pass Rate:** `{summary['passed_cases']} / {summary['total_cases']}`",
        f"- **Validity Detection Accuracy:** `{int(summary['validity_accuracy'] * 100)}%`",
        f"- **Average Exact Quote Match Ratio:** `{int(summary['avg_exact_quote_ratio'] * 100)}%`",
        f"- **Average Risk Category Recall:** `{int(summary['avg_category_recall'] * 100)}%`",
        "",
        "## Per-Case Benchmark Breakdown",
        "",
        "| ID | Type | Title | Valid Match | Schema | Flags | Exact Quote Ratio | Category Recall | Result |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for row in summary["cases"]:
        status = "PASS" if row["passed"] else "FAIL"
        lines.append(
            f"| {row['id']} | {row['type']} | {row['title']} | "
            f"{'Yes' if row['validity_match'] else 'No'} | "
            f"{'Yes' if row['schema_compliant'] else 'No'} | "
            f"{row['flags_count']} | {row['exact_quote_ratio']:.2f} | "
            f"{row['category_recall']:.2f} | **{status}** |"
        )
    lines.append("")
    return "\n".join(lines)


def main() -> None:
    load_dotenv(PROJECT_ROOT / ".env", override=False)
    parser = argparse.ArgumentParser(description="Evaluate T&C Buster prompt chain on 10 benchmark cases.")
    parser.add_argument("--mode", choices=["offline", "openai", "gemini", "live"], default="offline")
    parser.add_argument("--provider", choices=["openai", "gemini"], default=None)
    parser.add_argument("--model", default=None)
    parser.add_argument("--compare-versions", action="store_true")
    parser.add_argument("--write-report", action="store_true")
    args = parser.parse_args()

    summary = run_evaluation(
        mode=args.mode,
        provider=args.provider,
        compare_versions=args.compare_versions,
        model=args.model,
    )
    print(json.dumps(summary, indent=2))

    if args.write_report:
        DEFAULT_JSON_REPORT.write_text(json.dumps(summary, indent=2), encoding="utf-8")
        DEFAULT_MD_REPORT.write_text(format_markdown_report(summary), encoding="utf-8")


if __name__ == "__main__":
    main()
