"""
Prompt Chaining Runner Template (Updated for OpenAI 3-Step Chain)
T&C Buster — AI-Powered Terms and Conditions Simplifier (Problem C18)

Demonstrates the 3-step prompt chain:
  P1: Extract verbatim clauses by category
  P2: Simplify into plain language & flag potential risks
  P3: Verify supporting quotes against source text & format final JSON

Usage:
  Set OPENAI_API_KEY (or LLM_API_KEY) in your local environment, or run in offline fallback mode.
  Never commit API keys to Git.
"""

from __future__ import annotations

import json
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

# Support running directly via `python code/chain_runner_template.py`
if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from code.prompt_chain import (
    resolve_openai_config,
    run_prompt_chain,
    verify_quotes_against_source,
)


@dataclass
class ChainResult:
    """Container for the final structured analysis and human verification metrics."""

    summary: str
    key_obligations: list[str]
    risk_flags: list[dict[str, Any]]
    questions_to_consider: list[str]
    exact_quote_ratio: float


def run_placeholder_chain(policy_text: str, mode: str = "auto") -> dict[str, Any]:
    """
    Run the 3-step prompt chain using OpenAI API when configured, or deterministic
    offline fallback otherwise. Returns the UI-ready structured result dictionary.
    """
    output = run_prompt_chain(policy_text, mode=mode)
    return output["result"]


if __name__ == "__main__":
    sample = (
        "CloudNotes Pro offers a 7-day free trial followed by a paid monthly or annual subscription. "
        "Unless you cancel at least 48 hours before the end of your current billing period, your "
        "subscription will automatically renew at the then-current rate."
    )
    cfg = resolve_openai_config()
    active_mode = "openai" if cfg["api_key"] else "offline"
    print(f"Running T&C Buster chain in {active_mode} mode (model={cfg['model']})...")
    demo = run_placeholder_chain(sample, mode=active_mode)
    print(json.dumps(demo, indent=2))
