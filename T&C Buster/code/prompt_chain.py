"""
3-Step Prompt Chaining Engine for T&C Buster (OpenAI / OpenAI-Compatible + Offline Fallback).

Implements:
  - Prompt loading from `prompts/final/p1..p3` (single source of truth)
  - Section/paragraph chunking for long policies before P1 extraction
  - Sequential P1 -> P2 -> P3 execution against OpenAI Chat Completions API
  - Deterministic offline 3-step fallback when no API key is configured
  - Verbatim quote verification (`exact` | `partial` | `missing`) for human reading checks
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any

import httpx

PROJECT_ROOT = Path(__file__).resolve().parent.parent
PROMPTS_DIR = PROJECT_ROOT / "prompts"

DEFAULT_OPENAI_BASE_URL = "https://api.openai.com/v1"
DEFAULT_OPENAI_MODEL = "gpt-4o-mini"
DEFAULT_GEMINI_BASE_URL = "https://generativelanguage.googleapis.com/v1beta"
DEFAULT_GEMINI_MODEL = "gemini-2.5-flash"
DEFAULT_DISCLAIMER = (
    "Informational plain-language summary only; not legal advice. Verify highlighted quotes directly."
)

CLAUSE_CATEGORIES: tuple[str, ...] = (
    "data_collection_and_tracking",
    "third_party_sharing",
    "subscriptions_and_billing",
    "termination_and_suspension",
    "liability_and_disputes",
    "user_obligations",
)


class PromptChainError(RuntimeError):
    """Raised when an LLM API call fails or returns unrecoverable output."""


def load_prompt_blocks(markdown_path: Path) -> dict[str, str]:
    """
    Parse `## System Prompt` and `## User Prompt Template` (or `## Prompt Text`)
    code blocks from a prompt markdown file.
    """
    content = markdown_path.read_text(encoding="utf-8")
    sections: dict[str, str] = {}
    pattern = re.compile(r"^##\s+(.+?)\s*\n+```(?:text|json)?\n(.*?)\n```", re.MULTILINE | re.DOTALL)
    for heading, body in pattern.findall(content):
        sections[heading.strip().lower()] = body.strip()
    return sections


def _extract_json_payload(raw_text: str) -> dict[str, Any]:
    """Parse JSON from raw model text, stripping optional markdown code fences."""
    cleaned = raw_text.strip()
    fence_match = re.match(r"^```(?:json)?\s*\n(.*?)\n```$", cleaned, flags=re.DOTALL | re.IGNORECASE)
    if fence_match:
        cleaned = fence_match.group(1).strip()

    try:
        parsed = json.loads(cleaned)
    except json.JSONDecodeError:
        start = cleaned.find("{")
        end = cleaned.rfind("}")
        if start == -1 or end <= start:
            raise PromptChainError("Model response did not contain valid JSON.")
        try:
            parsed = json.loads(cleaned[start : end + 1])
        except json.JSONDecodeError as exc:
            raise PromptChainError(f"Failed to parse model JSON output: {exc}") from exc

    if not isinstance(parsed, dict):
        raise PromptChainError("Expected top-level JSON object from model.")
    return parsed


def resolve_llm_config(
    *,
    provider: str | None = None,
    api_key: str | None = None,
    base_url: str | None = None,
    model: str | None = None,
) -> dict[str, str]:
    """
    Resolve LLM provider (`gemini` or `openai`), API key, base URL, and model
    from explicit arguments or environment variables.
    """
    req_provider = (provider or "").strip().lower()
    req_url = (base_url or "").strip().rstrip("/")
    req_model = (model or "").strip()
    req_key = (api_key or "").strip()

    gemini_env_key = os.getenv("GEMINI_API_KEY", "").strip() or os.getenv("GOOGLE_API_KEY", "").strip()
    openai_env_key = os.getenv("OPENAI_API_KEY", "").strip()
    generic_env_key = os.getenv("LLM_API_KEY", "").strip()
    env_provider = os.getenv("LLM_PROVIDER", "").strip().lower()

    if req_provider in ("gemini", "google"):
        chosen_provider = "gemini"
    elif req_provider in ("openai", "openai_compatible"):
        chosen_provider = "openai"
    elif req_url and "generativelanguage.googleapis.com" in req_url and "/openai" not in req_url:
        chosen_provider = "gemini"
    elif req_url:
        chosen_provider = "openai"
    elif req_model.lower().startswith("gemini"):
        chosen_provider = "gemini"
    elif env_provider in ("gemini", "google"):
        chosen_provider = "gemini"
    elif gemini_env_key and not openai_env_key:
        chosen_provider = "gemini"
    else:
        chosen_provider = "openai"

    if chosen_provider == "gemini":
        resolved_key = req_key or gemini_env_key or generic_env_key or openai_env_key
        resolved_url = (
            req_url
            or os.getenv("GEMINI_BASE_URL", "").strip()
            or DEFAULT_GEMINI_BASE_URL
        ).rstrip("/")
        resolved_model = (
            req_model
            or os.getenv("GEMINI_MODEL", "").strip()
            or DEFAULT_GEMINI_MODEL
        )
    else:
        resolved_key = req_key or openai_env_key or generic_env_key
        resolved_url = (
            req_url
            or os.getenv("OPENAI_BASE_URL", "").strip()
            or DEFAULT_OPENAI_BASE_URL
        ).rstrip("/")
        resolved_model = (
            req_model
            or os.getenv("OPENAI_MODEL", "").strip()
            or DEFAULT_OPENAI_MODEL
        )

    return {
        "provider": chosen_provider,
        "api_key": resolved_key,
        "base_url": resolved_url,
        "model": resolved_model,
    }


def resolve_openai_config(
    api_key: str | None = None,
    base_url: str | None = None,
    model: str | None = None,
) -> dict[str, str]:
    """Backward-compatible helper delegating to `resolve_llm_config`."""
    return resolve_llm_config(api_key=api_key, base_url=base_url, model=model)


def _call_openai_chat(
    *,
    system_prompt: str,
    user_prompt: str,
    temperature: float,
    api_key: str,
    base_url: str,
    model: str,
    expect_json: bool = True,
    timeout_seconds: float = 60.0,
) -> str:
    """Invoke an OpenAI-compatible `/chat/completions` endpoint using `httpx`."""
    endpoint = f"{base_url}/chat/completions"
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }
    payload: dict[str, Any] = {
        "model": model,
        "temperature": temperature,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
    }
    if expect_json:
        payload["response_format"] = {"type": "json_object"}

    with httpx.Client(timeout=timeout_seconds) as client:
        response = client.post(endpoint, headers=headers, json=payload)
        if response.status_code == 400 and expect_json and "response_format" in response.text:
            payload.pop("response_format", None)
            response = client.post(endpoint, headers=headers, json=payload)

    if response.status_code >= 400:
        detail = response.text[:300]
        raise PromptChainError(f"OpenAI-compatible API error ({response.status_code}): {detail}")

    data = response.json()
    choices = data.get("choices") or []
    if not choices:
        raise PromptChainError("LLM API returned no completion choices.")
    message = choices[0].get("message") or {}
    content = message.get("content")
    if not isinstance(content, str) or not content.strip():
        raise PromptChainError("LLM API returned an empty message.")
    return content.strip()


def _call_gemini_generate_content(
    *,
    system_prompt: str,
    user_prompt: str,
    temperature: float,
    api_key: str,
    base_url: str,
    model: str,
    expect_json: bool = True,
    timeout_seconds: float = 60.0,
) -> str:
    """Invoke Google Gemini's native `:generateContent` REST endpoint using `httpx`."""
    clean_model = model.removeprefix("models/")
    endpoint = f"{base_url}/models/{clean_model}:generateContent"
    headers = {
        "x-goog-api-key": api_key,
        "Content-Type": "application/json",
    }
    generation_config: dict[str, Any] = {"temperature": temperature}
    if expect_json:
        generation_config["responseMimeType"] = "application/json"

    payload: dict[str, Any] = {
        "system_instruction": {"parts": [{"text": system_prompt}]},
        "generationConfig": generation_config,
        "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
    }

    with httpx.Client(timeout=timeout_seconds) as client:
        response = client.post(endpoint, headers=headers, json=payload)

    if response.status_code >= 400:
        detail = response.text[:300]
        raise PromptChainError(f"Gemini API error ({response.status_code}): {detail}")

    data = response.json()
    candidates = data.get("candidates") or []
    if not candidates:
        raise PromptChainError("Gemini API returned no candidates.")
    parts = (candidates[0].get("content") or {}).get("parts") or []
    text_parts = [str(p.get("text", "")) for p in parts if isinstance(p, dict) and p.get("text")]
    combined = "\n".join(text_parts).strip()
    if not combined:
        raise PromptChainError("Gemini API returned an empty response.")
    return combined


def _call_llm(
    *,
    provider: str,
    system_prompt: str,
    user_prompt: str,
    temperature: float,
    api_key: str,
    base_url: str,
    model: str,
    expect_json: bool = True,
    timeout_seconds: float = 60.0,
) -> str:
    """Dispatch an LLM step to either native Gemini or OpenAI-compatible chat completions."""
    if provider == "gemini":
        return _call_gemini_generate_content(
            system_prompt=system_prompt,
            user_prompt=user_prompt,
            temperature=temperature,
            api_key=api_key,
            base_url=base_url,
            model=model,
            expect_json=expect_json,
            timeout_seconds=timeout_seconds,
        )
    return _call_openai_chat(
        system_prompt=system_prompt,
        user_prompt=user_prompt,
        temperature=temperature,
        api_key=api_key,
        base_url=base_url,
        model=model,
        expect_json=expect_json,
        timeout_seconds=timeout_seconds,
    )


def chunk_policy_text(policy_text: str, max_chars: int = 9000) -> list[str]:
    """
    Split long policies along paragraph or sentence boundaries so multi-page
    terms stay within single-step extraction limits without breaking clauses.
    """
    text = policy_text.strip()
    if len(text) <= max_chars:
        return [text] if text else []

    paragraphs = [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]
    chunks: list[str] = []
    current: list[str] = []
    current_len = 0

    for para in paragraphs:
        if len(para) > max_chars:
            if current:
                chunks.append("\n\n".join(current))
                current = []
                current_len = 0
            sentences = re.split(r"(?<=[.!?])\s+", para)
            buf: list[str] = []
            buf_len = 0
            for sentence in sentences:
                if buf and buf_len + len(sentence) + 1 > max_chars:
                    chunks.append(" ".join(buf))
                    buf = [sentence]
                    buf_len = len(sentence)
                else:
                    buf.append(sentence)
                    buf_len += len(sentence) + 1
            if buf:
                chunks.append(" ".join(buf))
            continue

        if current and current_len + len(para) + 2 > max_chars:
            chunks.append("\n\n".join(current))
            current = [para]
            current_len = len(para)
        else:
            current.append(para)
            current_len += len(para) + 2

    if current:
        chunks.append("\n\n".join(current))
    return chunks


def _empty_clauses() -> dict[str, list[str]]:
    return {cat: [] for cat in CLAUSE_CATEGORIES}


def _merge_p1_outputs(chunk_outputs: list[dict[str, Any]]) -> dict[str, Any]:
    """Consolidate P1 clause extractions across chunks while deduplicating quotes."""
    merged_clauses = _empty_clauses()
    seen = {cat: set() for cat in CLAUSE_CATEGORIES}
    any_valid = False
    notes: list[str] = []

    for item in chunk_outputs:
        if item.get("is_valid_policy", True):
            any_valid = True
        note = str(item.get("note", "")).strip()
        if note:
            notes.append(note)
        clauses = item.get("clauses") or {}
        for cat in CLAUSE_CATEGORIES:
            for quote in clauses.get(cat) or []:
                if not isinstance(quote, str):
                    continue
                clean = quote.strip()
                norm = " ".join(clean.split()).lower()
                if clean and norm not in seen[cat]:
                    seen[cat].add(norm)
                    merged_clauses[cat].append(clean)

    return {
        "is_valid_policy": any_valid,
        "note": " ".join(dict.fromkeys(notes)),
        "clauses": merged_clauses,
    }


def _normalize_for_match(text: str) -> str:
    """Normalize whitespace, smart quotes, and dashes for resilient quote matching."""
    translated = text.translate(
        str.maketrans(
            {
                "\u201c": '"',
                "\u201d": '"',
                "\u201e": '"',
                "\u2018": "'",
                "\u2019": "'",
                "\u2013": "-",
                "\u2014": "-",
                "\u2212": "-",
                "\u00a0": " ",
            }
        )
    )
    return " ".join(translated.split()).lower()


def verify_quotes_against_source(
    policy_text: str,
    risk_flags: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], float]:
    """
    Deterministic grounding check for human reading accuracy.
    Verifies whether each `supporting_quote` exists verbatim in `policy_text`.
    """
    normalized_source = _normalize_for_match(policy_text)
    verified_count = 0
    updated_flags: list[dict[str, Any]] = []

    for idx, flag in enumerate(risk_flags, start=1):
        quote = str(flag.get("supporting_quote", "")).strip()
        normalized_quote = _normalize_for_match(quote)

        if normalized_quote and normalized_quote in normalized_source:
            match_status = "exact"
            verified_count += 1
        elif normalized_quote and any(
            len(part.strip()) > 18 and part.strip() in normalized_source
            for part in re.split(r"[,;.]|\.\.\.|\u2026", normalized_quote)
        ):
            match_status = "partial"
        else:
            match_status = "missing"

        updated_flags.append(
            {
                "id": flag.get("id") or f"R{idx}",
                "title": str(flag.get("title", "Flagged Clause")).strip(),
                "category": str(flag.get("category", "Other")).strip(),
                "severity": _normalize_severity(flag.get("severity", "Medium")),
                "why_it_matters": str(flag.get("why_it_matters", "")).strip(),
                "supporting_quote": quote,
                "quote_match": match_status,
                "human_check_prompt": str(
                    flag.get("human_check_prompt", "Verify this excerpt directly in the source policy.")
                ).strip(),
            }
        )

    ratio = verified_count / len(risk_flags) if risk_flags else 1.0
    return updated_flags, round(ratio, 2)


def _normalize_severity(value: Any) -> str:
    label = str(value).strip().capitalize()
    return label if label in ("High", "Medium", "Low") else "Medium"


def _split_sentences(text: str) -> list[str]:
    """Split text by line breaks first, then sentence boundaries, keeping quotes concise."""
    sentences: list[str] = []
    for raw_line in re.split(r"\n+", text):
        cleaned_line = " ".join(raw_line.split())
        if not cleaned_line:
            continue
        for part in re.split(r"(?<=[.!?])\s+", cleaned_line):
            item = part.strip()
            if item:
                sentences.append(item)
    return sentences


def _build_p3_source_context(
    cleaned_text: str,
    p1_merged: dict[str, Any],
    p2_json: dict[str, Any],
    max_chars: int = 24000,
) -> str:
    """
    Build P3 verification context for long policies without silently dropping
    clauses located past the first 24,000 characters.
    """
    if len(cleaned_text) <= max_chars:
        return cleaned_text

    paragraphs = [p.strip() for p in re.split(r"\n\s*\n|\n", cleaned_text) if p.strip()]
    quotes: list[str] = []
    for flag in p2_json.get("risk_flags") or []:
        q = str(flag.get("supporting_quote") or "").strip()
        if q:
            quotes.append(_normalize_for_match(q))
    for cat in CLAUSE_CATEGORIES:
        for q in (p1_merged.get("clauses") or {}).get(cat) or []:
            if isinstance(q, str) and q.strip():
                quotes.append(_normalize_for_match(q))

    selected: list[str] = []
    used_indices: set[int] = set()
    total_len = 0

    for idx, para in enumerate(paragraphs):
        norm_para = _normalize_for_match(para)
        if any(q and (q in norm_para or norm_para in q) for q in quotes):
            if total_len + len(para) + 2 <= max_chars:
                selected.append(para)
                used_indices.add(idx)
                total_len += len(para) + 2

    # Fill remaining budget sequentially from the start so general context is preserved
    for idx, para in enumerate(paragraphs):
        if idx in used_indices:
            continue
        if total_len + len(para) + 2 > max_chars:
            break
        selected.append(para)
        total_len += len(para) + 2

    return "\n\n".join(selected) if selected else cleaned_text[:max_chars]


_LEGAL_HINT_RE = re.compile(
    r"\b(terms|privacy|policy|collect|data|personal|cookies|subscri\w*|renew\w*|cancel\w*|"
    r"terminat\w*|suspend\w*|arbitration|liability|liable|indemnif\w*|account|consent|"
    r"third[- ]party|license|refund\w*|biometric|tracking|telemetry|governing law|dispute\w*|"
    r"metadata|service partner\w*|uploaded files|process your|by using|these rules)\b",
    re.IGNORECASE,
)

_NON_POLICY_HINT_RE = re.compile(
    r"^\s*(hey|hi|hello|write a |can you |how do i |def |import |select \* from )",
    re.IGNORECASE,
)


def _offline_p1_extract(policy_text: str) -> dict[str, Any]:
    """Deterministic Stage 1 (P1) verbatim clause extractor for offline fallback mode."""
    trimmed = policy_text.strip()
    legal_hits = len(_LEGAL_HINT_RE.findall(trimmed))
    if len(trimmed) < 40 or legal_hits == 0 or (_NON_POLICY_HINT_RE.search(trimmed) and legal_hits < 2):
        return {
            "is_valid_policy": False,
            "note": "Input does not appear to contain Terms of Service or Privacy Policy clauses.",
            "clauses": _empty_clauses(),
        }

    sentences = _split_sentences(trimmed)
    clauses = _empty_clauses()
    category_patterns: dict[str, re.Pattern[str]] = {
        "data_collection_and_tracking": re.compile(
            r"(collect|gps|location|biometric|heart[- ]rate|device identifier|cookies|telemetry|track|usage data|contacts|process your)",
            re.IGNORECASE,
        ),
        "third_party_sharing": re.compile(
            r"(third[- ]party|advertis|affiliat|service partner|wellness partner|monetiz|sell|share .*data|analytics vendor)",
            re.IGNORECASE,
        ),
        "subscriptions_and_billing": re.compile(
            r"(auto[- ]?renew|automatically renew|billing|subscription|non[- ]?refundable|restocking fee|inactivity fee|price|pricing|free trial|charge)",
            re.IGNORECASE,
        ),
        "termination_and_suspension": re.compile(
            r"(terminat|suspend|without notice|delete|closure|cancel|read-only|update these rules)",
            re.IGNORECASE,
        ),
        "liability_and_disputes": re.compile(
            r"(arbitration|class[- ]action|waive|liable|liability|indemnif|dispute|governing law|disclaimer|hipaa|reverse|chargeback)",
            re.IGNORECASE,
        ),
        "user_obligations": re.compile(
            r"(you agree|responsible for|at least \d+ years|password|license|grant .*license|must not|prohibited|credit check)",
            re.IGNORECASE,
        ),
    }

    for sentence in sentences:
        for cat, pattern in category_patterns.items():
            if pattern.search(sentence) and sentence not in clauses[cat]:
                clauses[cat].append(sentence)

    return {
        "is_valid_policy": True,
        "note": "",
        "clauses": clauses,
    }


_RISK_RULES: tuple[dict[str, Any], ...] = (
    {
        "pattern": re.compile(r"(arbitration|class[- ]action|waive your right)", re.IGNORECASE),
        "title": "Mandatory Arbitration & Class-Action Waiver",
        "category": "Liability",
        "severity": "High",
        "why_it_matters": "You may be giving up your right to sue in court or join a group lawsuit if a dispute happens.",
        "human_check_prompt": "Check whether a small-claims court exception or time-limited opt-out exists.",
    },
    {
        "pattern": re.compile(
            r"(personally identifiable.*third[- ]party|advertis\w* network|monetiz\w*|sell.*data|wellness partner|share.*data.*partner|service partner)",
            re.IGNORECASE,
        ),
        "title": "Third-Party Data Sharing or Monetization",
        "category": "Data Sharing",
        "severity": "High",
        "why_it_matters": "Your usage, personal, or partner-linked data may be shared with external ad networks or partners.",
        "human_check_prompt": "Verify exactly who receives your data and whether there is an opt-out.",
    },
    {
        "pattern": re.compile(r"(auto[- ]?renew|automatically renew|automatically charged|stored payment method)", re.IGNORECASE),
        "title": "Automatic Subscription Renewal",
        "category": "Subscriptions",
        "severity": "High",
        "why_it_matters": "Your plan renews and charges your saved payment method automatically unless canceled ahead of the cutoff.",
        "human_check_prompt": "Check the exact cancellation cutoff window and where to cancel.",
    },
    {
        "pattern": re.compile(r"(non[- ]?refundable|restocking fee|inactivity fee|no refund)", re.IGNORECASE),
        "title": "Non-Refundable Fees or Extra Charges",
        "category": "Subscriptions",
        "severity": "Medium",
        "why_it_matters": "Payments, returns, or dormant accounts may incur fees or have strict no-refund rules.",
        "human_check_prompt": "Check whether local consumer laws override the no-refund wording.",
    },
    {
        "pattern": re.compile(r"(biometric|precise gps|precise location|model training|train .*ai|improve .*models)", re.IGNORECASE),
        "title": "Sensitive Tracking or AI Training Use",
        "category": "Tracking",
        "severity": "High",
        "why_it_matters": "Sensitive location, biometric data, or user uploads may be collected or used to train automated systems.",
        "human_check_prompt": "Look for settings to disable location tracking or opt out of AI model training.",
    },
    {
        "pattern": re.compile(r"(royalty-free|worldwide.*license|sublicensable license|modify.*distribute)", re.IGNORECASE),
        "title": "Broad Reusable License Over Your Content",
        "category": "Liability",
        "severity": "Medium",
        "why_it_matters": "Uploading content grants the service broad permission to host, modify, or distribute it without paying you.",
        "human_check_prompt": "Check whether deleting your content or account revokes this license.",
    },
    {
        "pattern": re.compile(r"(suspend or terminate.*without notice|cancel any order|whenever necessary|modify.*pricing)", re.IGNORECASE),
        "title": "Unilateral Termination or Term Changes",
        "category": "Termination",
        "severity": "Medium",
        "why_it_matters": "The provider can suspend accounts, cancel orders, or change pricing and rules with minimal or no notice.",
        "human_check_prompt": "Confirm how much advance notice is promised and if there is an appeal path.",
    },
    {
        "pattern": re.compile(r"(permanently deleted|indemnif|not liable|maximum liability|as-is)", re.IGNORECASE),
        "title": "Data Deletion or Liability Cap",
        "category": "Liability",
        "severity": "Medium",
        "why_it_matters": "Your stored files may be permanently erased after closure, or the provider caps what they owe if something goes wrong.",
        "human_check_prompt": "Verify the export window before deletion and the stated liability cap.",
    },
)


def _offline_p2_and_p3(policy_text: str, p1_result: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    """Deterministic Stage 2 (P2) & Stage 3 (P3) processing for offline fallback mode."""
    if not p1_result.get("is_valid_policy"):
        invalid_out = {
            "is_valid_policy": False,
            "summary": (
                "The submitted text does not appear to be a Terms of Service or Privacy Policy. "
                "No clauses were extracted or flagged."
            ),
            "key_obligations": [],
            "risk_flags": [],
            "questions_to_consider": [
                "Please paste or upload a Terms of Service, End User License Agreement, or Privacy Policy excerpt."
            ],
            "disclaimer": DEFAULT_DISCLAIMER,
        }
        return invalid_out, invalid_out

    clauses = p1_result["clauses"]
    candidate_quotes: list[str] = []
    for cat in CLAUSE_CATEGORIES:
        for q in clauses.get(cat, []):
            if q not in candidate_quotes:
                candidate_quotes.append(q)
    if not candidate_quotes:
        candidate_quotes = _split_sentences(policy_text)

    risk_flags: list[dict[str, Any]] = []
    used_quotes: set[str] = set()
    for rule in _RISK_RULES:
        for quote in candidate_quotes:
            if quote in used_quotes:
                continue
            if rule["pattern"].search(quote):
                used_quotes.add(quote)
                risk_flags.append(
                    {
                        "id": f"R{len(risk_flags) + 1}",
                        "title": rule["title"],
                        "category": rule["category"],
                        "severity": rule["severity"],
                        "why_it_matters": rule["why_it_matters"],
                        "supporting_quote": quote,
                        "human_check_prompt": rule["human_check_prompt"],
                    }
                )
                break

    obligations: list[str] = []
    for q in clauses.get("user_obligations", [])[:3]:
        obligations.append(f"Review obligation: {q}")
    if clauses.get("subscriptions_and_billing"):
        obligations.append("Track renewal deadlines, fees, and refund conditions before the billing period resets.")
    if not obligations:
        obligations.append("Review highlighted excerpts directly against the source policy before agreeing.")

    # Detect missing disclosures for tailored human verification questions
    lower_text = policy_text.lower()
    questions: list[str] = []
    if not re.search(r"(retain|retention|deleted? after \d+|days after)", lower_text):
        questions.append("Missing detail: How long does the provider keep your data after you close your account?")
    if "opt-out" not in lower_text and "opt out" not in lower_text:
        questions.append("Missing detail: Is there a clear way to opt out of data sharing, tracking, or arbitration?")
    if not re.search(r"(contact|email|support|dpo|privacy@)", lower_text):
        questions.append("Missing detail: Who do you contact to request data deletion or appeal an account decision?")
    if not questions:
        questions.append("Do all renewal timelines, data-sharing partners, and dispute rules match your expectations?")

    sentences_count = len(_split_sentences(policy_text))
    if risk_flags:
        top_titles = ", ".join(f["title"].lower() for f in risk_flags[:3])
        summary = (
            f"This policy excerpt ({sentences_count} sentences) highlights {len(risk_flags)} potentially impactful "
            f"condition(s), including {top_titles}. Review each highlighted quote below before accepting."
        )
    else:
        summary = (
            f"This short policy excerpt ({sentences_count} sentences) did not trigger common high-risk legal clauses "
            f"such as forced arbitration, auto-renewal, or ad-network sharing. Verify any missing retention or contact details directly."
        )

    p2_out = {
        "summary": summary,
        "key_obligations": obligations,
        "risk_flags": risk_flags,
    }
    verified_flags, exact_ratio = verify_quotes_against_source(policy_text, risk_flags)
    p3_out = {
        "is_valid_policy": True,
        "summary": summary,
        "key_obligations": obligations,
        "risk_flags": verified_flags,
        "questions_to_consider": questions[:5],
        "exact_quote_ratio": exact_ratio,
        "disclaimer": DEFAULT_DISCLAIMER,
    }
    return p2_out, p3_out


def run_prompt_chain(
    policy_text: str,
    *,
    mode: str = "auto",
    provider: str | None = None,
    api_key: str | None = None,
    base_url: str | None = None,
    model: str | None = None,
    chunk_char_limit: int = 9000,
) -> dict[str, Any]:
    """
    Execute the 3-step T&C Buster prompt chain (`P1 -> P2 -> P3`).

    Args:
        policy_text: Raw Terms of Service or Privacy Policy string.
        mode: `"auto"` (use live LLM if API key exists, else offline fallback),
              `"live"` / `"openai"` / `"gemini"` (require API key), or `"offline"` (deterministic fallback).
        provider: Optional provider override (`"gemini"` or `"openai"`).
        api_key: Optional API key for this call.
        base_url: Optional endpoint base URL.
        model: Optional model name (defaults to `gemini-2.5-flash` for Gemini or `gpt-4o-mini` for OpenAI).
        chunk_char_limit: Character threshold per chunk during P1 extraction.

    Returns:
        Structured dictionary with `result`, `chain_trace` (`p1`, `p2`),
        `execution_mode`, `provider`, `model`, `chunk_count`, and `exact_quote_ratio`.
    """
    cleaned_text = policy_text.strip()
    effective_provider = "gemini" if mode == "gemini" else provider
    config = resolve_llm_config(
        provider=effective_provider,
        api_key=api_key,
        base_url=base_url,
        model=model,
    )
    live_requested = mode in ("live", "openai", "gemini")
    use_live_llm = live_requested or (mode == "auto" and bool(config["api_key"]))

    if live_requested and not config["api_key"]:
        raise PromptChainError(
            "Live LLM mode was requested, but no API key was provided. "
            "Set GEMINI_API_KEY / OPENAI_API_KEY in your environment or paste a session key in the UI."
        )

    if not use_live_llm:
        chunks = chunk_policy_text(cleaned_text, max_chars=chunk_char_limit)
        p1 = _offline_p1_extract(cleaned_text)
        p2, p3 = _offline_p2_and_p3(cleaned_text, p1)
        return {
            "execution_mode": "offline_fallback",
            "provider": "offline",
            "model": "deterministic-3stage-fallback",
            "chunk_count": len(chunks),
            "exact_quote_ratio": p3.get("exact_quote_ratio", 1.0),
            "chain_trace": {"p1_clauses": p1, "p2_analysis": p2},
            "result": p3,
        }

    exec_mode = "gemini_live" if config["provider"] == "gemini" else "openai_live"

    # Live 3-step prompt chain using prompts/final/p1..p3
    p1_blocks = load_prompt_blocks(PROMPTS_DIR / "final" / "p1_clause_extractor.md")
    p2_blocks = load_prompt_blocks(PROMPTS_DIR / "final" / "p2_simplifier_risk_analyzer.md")
    p3_blocks = load_prompt_blocks(PROMPTS_DIR / "final" / "p3_human_check_formatter.md")

    chunks = chunk_policy_text(cleaned_text, max_chars=chunk_char_limit)
    if not chunks:
        p1_merged = {
            "is_valid_policy": False,
            "note": "Input policy text is empty.",
            "clauses": _empty_clauses(),
        }
    else:
        p1_chunk_results: list[dict[str, Any]] = []
        for chunk in chunks:
            p1_user = p1_blocks["user prompt template"].replace("{policy_text}", chunk)
            p1_raw = _call_llm(
                provider=config["provider"],
                system_prompt=p1_blocks["system prompt"],
                user_prompt=p1_user,
                temperature=0.1,
                api_key=config["api_key"],
                base_url=config["base_url"],
                model=config["model"],
            )
            p1_chunk_results.append(_extract_json_payload(p1_raw))
        p1_merged = _merge_p1_outputs(p1_chunk_results)

    if not p1_merged.get("is_valid_policy", True):
        note = p1_merged.get("note") or "Input does not appear to be a valid Terms of Service or Privacy Policy."
        invalid_result = {
            "is_valid_policy": False,
            "summary": note,
            "key_obligations": [],
            "risk_flags": [],
            "questions_to_consider": [
                "Please paste or upload a Terms of Service, End User License Agreement, or Privacy Policy."
            ],
            "exact_quote_ratio": 1.0,
            "disclaimer": DEFAULT_DISCLAIMER,
        }
        return {
            "execution_mode": exec_mode,
            "provider": config["provider"],
            "model": config["model"],
            "chunk_count": len(chunks),
            "exact_quote_ratio": 1.0,
            "chain_trace": {"p1_clauses": p1_merged, "p2_analysis": None},
            "result": invalid_result,
        }

    # Step 2: Plain-Language Simplifier & Risk Analyzer
    p2_user = p2_blocks["user prompt template"].replace(
        "{extracted_clauses_json}", json.dumps(p1_merged, indent=2)
    )
    p2_raw = _call_llm(
        provider=config["provider"],
        system_prompt=p2_blocks["system prompt"],
        user_prompt=p2_user,
        temperature=0.2,
        api_key=config["api_key"],
        base_url=config["base_url"],
        model=config["model"],
    )
    p2_json = _extract_json_payload(p2_raw)

    # Step 3: Grounding Check & Human Verification Formatter
    # For very long policies, gather paragraphs covering extracted clauses so late-document quotes stay visible
    p3_source_context = _build_p3_source_context(cleaned_text, p1_merged, p2_json, max_chars=24000)
    p3_user = (
        p3_blocks["user prompt template"]
        .replace("{policy_text}", p3_source_context)
        .replace("{step2_analysis_json}", json.dumps(p2_json, indent=2))
    )
    p3_raw = _call_llm(
        provider=config["provider"],
        system_prompt=p3_blocks["system prompt"],
        user_prompt=p3_user,
        temperature=0.0,
        api_key=config["api_key"],
        base_url=config["base_url"],
        model=config["model"],
    )
    p3_json = _extract_json_payload(p3_raw)

    # Always run deterministic quote check against full source text as final grounding guard
    verified_flags, exact_ratio = verify_quotes_against_source(
        cleaned_text, p3_json.get("risk_flags") or p2_json.get("risk_flags") or []
    )
    final_result = {
        "is_valid_policy": True,
        "summary": str(p3_json.get("summary") or p2_json.get("summary") or "").strip(),
        "key_obligations": [str(x) for x in (p3_json.get("key_obligations") or p2_json.get("key_obligations") or [])],
        "risk_flags": verified_flags,
        "questions_to_consider": [str(x) for x in (p3_json.get("questions_to_consider") or [])],
        "exact_quote_ratio": exact_ratio,
        "disclaimer": DEFAULT_DISCLAIMER,
    }

    return {
        "execution_mode": exec_mode,
        "provider": config["provider"],
        "model": config["model"],
        "chunk_count": len(chunks),
        "exact_quote_ratio": exact_ratio,
        "chain_trace": {"p1_clauses": p1_merged, "p2_analysis": p2_json},
        "result": final_result,
    }
