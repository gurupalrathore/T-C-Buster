"""Comprehensive unit and integration tests for T&C Buster."""

from __future__ import annotations

import asyncio
import io
import json
import sys
import zipfile
import zlib
from pathlib import Path
from unittest.mock import patch

import httpx
import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from code.app_server import app
from code.evaluate_prompts import run_evaluation
from code.file_parser import FileExtractionError, extract_text_from_bytes
from code.prompt_chain import (
    PromptChainError,
    _build_p3_source_context,
    chunk_policy_text,
    resolve_llm_config,
    run_prompt_chain,
    verify_quotes_against_source,
)


def _make_docx_bytes(paragraphs: list[str]) -> bytes:
    """Create a minimal valid `.docx` archive in memory."""
    ns = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
    p_xml = "".join(f"<w:p><w:r><w:t>{p}</w:t></w:r></w:p>" for p in paragraphs)
    doc_xml = f'<?xml version="1.0" encoding="UTF-8"?><w:document xmlns:w="{ns}"><w:body>{p_xml}</w:body></w:document>'
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("word/document.xml", doc_xml.encode("utf-8"))
    return buf.getvalue()


def _make_pdf_bytes(text: str) -> bytes:
    """Create a minimal valid compressed PDF in memory containing `text`."""
    escaped = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
    stream_body = zlib.compress(f"BT /F1 12 Tf 72 720 Td ({escaped}) Tj ET".encode("latin-1"))
    pdf = (
        b"%PDF-1.4\n"
        b"1 0 obj<<>>endobj\n"
        b"2 0 obj<< /Length " + str(len(stream_body)).encode("ascii") + b" /Filter /FlateDecode >>\nstream\n"
        + stream_body
        + b"\nendstream\nendobj\n"
        b"%%EOF\n"
    )
    return pdf


class TestFileParser:
    def test_extracts_txt_and_md(self) -> None:
        res = extract_text_from_bytes("terms.txt", b"By signing up, you agree to binding arbitration.")
        assert res["extractor"] == "plain_text"
        assert "binding arbitration" in str(res["text"])

        md = extract_text_from_bytes("privacy.md", b"# Privacy\n\nWe collect device telemetry.")
        assert md["extension"] == ".md"
        assert "device telemetry" in str(md["text"])

    def test_extracts_html_ignoring_scripts(self) -> None:
        html_bytes = b"<html><head><script>alert(1)</script></head><body><h1>Terms</h1><p>Auto-renewal applies.</p></body></html>"
        res = extract_text_from_bytes("policy.html", html_bytes)
        assert res["extractor"] == "html_parser"
        assert "Auto-renewal applies." in str(res["text"])
        assert "alert(1)" not in str(res["text"])

    def test_extracts_docx(self) -> None:
        docx_bytes = _make_docx_bytes(["Terms of Use", "Fees are non-refundable once billed."])
        res = extract_text_from_bytes("policy.docx", docx_bytes)
        assert res["extractor"] == "docx_xml"
        assert "Fees are non-refundable once billed." in str(res["text"])

    def test_extracts_pdf(self) -> None:
        pdf_bytes = _make_pdf_bytes("Mandatory arbitration waives class action rights.")
        res = extract_text_from_bytes("terms.pdf", pdf_bytes)
        assert "Mandatory arbitration waives class action rights." in str(res["text"])

    def test_rejects_unsupported_extension(self) -> None:
        with pytest.raises(FileExtractionError):
            extract_text_from_bytes("image.png", b"PNGDATA")


class TestQuoteVerificationAndChunking:
    def test_verify_quotes_exact_partial_missing(self) -> None:
        source = "We collect GPS location. Any disputes shall be resolved through binding arbitration, and you waive class actions."
        flags = [
            {"id": "R1", "supporting_quote": "We collect GPS location."},
            {"id": "R2", "supporting_quote": "Any disputes shall be resolved through binding arbitration, paraphrased ending"},
            {"id": "R3", "supporting_quote": "Completely fabricated quote not in text"},
        ]
        updated, ratio = verify_quotes_against_source(source, flags)
        assert [f["quote_match"] for f in updated] == ["exact", "partial", "missing"]
        assert ratio == 0.33

    def test_verify_quotes_multiline_and_smart_quotes(self) -> None:
        source = (
            "Section 1.\n\n"
            + ("Filler policy text for ordinary terms. " * 700)
            + "\n\nSection 9.\n“Any disputes arising\nfrom these terms” shall be resolved — through binding individual arbitration."
        )
        quote = '"Any disputes arising from these terms" shall be resolved - through binding individual arbitration.'
        updated, ratio = verify_quotes_against_source(source, [{"id": "R1", "supporting_quote": quote}])
        assert updated[0]["quote_match"] == "exact"
        assert ratio == 1.0

        p3_ctx = _build_p3_source_context(
            source,
            {"clauses": {"liability_and_disputes": [quote]}},
            {"risk_flags": [{"supporting_quote": quote}]},
            max_chars=24000,
        )
        assert "binding individual arbitration" in p3_ctx

    def test_chunk_policy_text_splits_long_documents(self) -> None:
        p1 = "Paragraph one about data collection. " * 20
        p2 = "Paragraph two about auto-renewal billing. " * 20
        long_text = f"{p1}\n\n{p2}"
        chunks = chunk_policy_text(long_text, max_chars=800)
        assert len(chunks) >= 2
        assert "data collection" in chunks[0]
        assert "auto-renewal" in chunks[-1]


class TestPromptChainAndEvaluation:
    def test_offline_10_case_evaluation_passes(self) -> None:
        summary = run_evaluation(mode="offline")
        assert summary["total_cases"] == 10
        assert summary["passed_cases"] == 10
        assert summary["avg_exact_quote_ratio"] == 1.0

    def test_openai_mode_requires_api_key(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv("OPENAI_API_KEY", raising=False)
        monkeypatch.delenv("GEMINI_API_KEY", raising=False)
        monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
        monkeypatch.delenv("LLM_API_KEY", raising=False)
        with pytest.raises(PromptChainError):
            run_prompt_chain("Some policy text about binding arbitration and data sharing.", mode="openai")

    def test_gemini_env_auto_detection(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv("OPENAI_API_KEY", raising=False)
        monkeypatch.setenv("GEMINI_API_KEY", "AIza-fake-env")
        cfg = resolve_llm_config()
        assert cfg["provider"] == "gemini"
        assert cfg["model"] == "gemini-2.5-flash"
        assert cfg["api_key"] == "AIza-fake-env"

    def test_mocked_gemini_3step_chain_executes_p1_p2_p3(self) -> None:
        policy = (
            "By using SampleApp, you agree to automatic renewal every month unless canceled 48 hours prior. "
            "All disputes are subject to binding individual arbitration."
        )
        p1_payload = json.dumps(
            {
                "is_valid_policy": True,
                "note": "",
                "clauses": {
                    "data_collection_and_tracking": [],
                    "third_party_sharing": [],
                    "subscriptions_and_billing": [
                        "you agree to automatic renewal every month unless canceled 48 hours prior."
                    ],
                    "termination_and_suspension": [],
                    "liability_and_disputes": ["All disputes are subject to binding individual arbitration."],
                    "user_obligations": [],
                },
            }
        )
        p2_payload = json.dumps(
            {
                "summary": "SampleApp renews automatically each month.",
                "key_obligations": ["Cancel 48 hours before renewal."],
                "risk_flags": [
                    {
                        "id": "R1",
                        "title": "48-Hour Auto-Renewal Cutoff",
                        "category": "Subscriptions",
                        "severity": "High",
                        "why_it_matters": "You are billed automatically if you miss the 48-hour cutoff.",
                        "supporting_quote": "you agree to automatic renewal every month unless canceled 48 hours prior.",
                    }
                ],
            }
        )
        p3_payload = json.dumps(
            {
                "summary": "SampleApp renews automatically each month.",
                "key_obligations": ["Cancel 48 hours before renewal."],
                "risk_flags": [
                    {
                        "id": "R1",
                        "title": "48-Hour Auto-Renewal Cutoff",
                        "category": "Subscriptions",
                        "severity": "High",
                        "why_it_matters": "You are billed automatically if you miss the 48-hour cutoff.",
                        "supporting_quote": "you agree to automatic renewal every month unless canceled 48 hours prior.",
                        "quote_match": "exact",
                        "human_check_prompt": "Verify the cancellation cutoff window.",
                    }
                ],
                "questions_to_consider": ["Are renewal reminders emailed before charging?"],
            }
        )

        responses = iter([p1_payload, p2_payload, p3_payload])
        captured_calls: list[dict[str, object]] = []

        def fake_post(self, url, headers=None, json=None):
            captured_calls.append({"url": url, "headers": headers, "json": json})
            content = next(responses)
            return httpx.Response(
                200,
                json={"candidates": [{"content": {"parts": [{"text": content}]}}]},
            )

        with patch.object(httpx.Client, "post", fake_post):
            result = run_prompt_chain(
                policy,
                mode="gemini",
                api_key="AIza-test-fake",
                model="gemini-2.5-flash",
            )

        assert len(captured_calls) == 3
        assert captured_calls[0]["url"] == (
            "https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent"
        )
        assert captured_calls[0]["headers"]["x-goog-api-key"] == "AIza-test-fake"
        assert captured_calls[0]["json"]["generationConfig"]["responseMimeType"] == "application/json"
        assert result["execution_mode"] == "gemini_live"
        assert result["provider"] == "gemini"
        assert result["exact_quote_ratio"] == 1.0

    def test_mocked_openai_3step_chain_executes_p1_p2_p3(self) -> None:
        policy = (
            "By using SampleApp, you agree to automatic renewal every month unless canceled 48 hours prior. "
            "All disputes are subject to binding individual arbitration."
        )
        p1_payload = json.dumps(
            {
                "is_valid_policy": True,
                "note": "",
                "clauses": {
                    "data_collection_and_tracking": [],
                    "third_party_sharing": [],
                    "subscriptions_and_billing": [
                        "you agree to automatic renewal every month unless canceled 48 hours prior."
                    ],
                    "termination_and_suspension": [],
                    "liability_and_disputes": ["All disputes are subject to binding individual arbitration."],
                    "user_obligations": [],
                },
            }
        )
        p2_payload = json.dumps(
            {
                "summary": "SampleApp renews automatically each month and requires private arbitration for disputes.",
                "key_obligations": ["Cancel 48 hours before renewal."],
                "risk_flags": [
                    {
                        "id": "R1",
                        "title": "48-Hour Auto-Renewal Cutoff",
                        "category": "Subscriptions",
                        "severity": "High",
                        "why_it_matters": "You are billed automatically if you miss the 48-hour cutoff.",
                        "supporting_quote": "you agree to automatic renewal every month unless canceled 48 hours prior.",
                    }
                ],
            }
        )
        p3_payload = json.dumps(
            {
                "summary": "SampleApp renews automatically each month and requires private arbitration for disputes.",
                "key_obligations": ["Cancel 48 hours before renewal."],
                "risk_flags": [
                    {
                        "id": "R1",
                        "title": "48-Hour Auto-Renewal Cutoff",
                        "category": "Subscriptions",
                        "severity": "High",
                        "why_it_matters": "You are billed automatically if you miss the 48-hour cutoff.",
                        "supporting_quote": "you agree to automatic renewal every month unless canceled 48 hours prior.",
                        "quote_match": "exact",
                        "human_check_prompt": "Verify the cancellation cutoff window.",
                    }
                ],
                "questions_to_consider": ["Are renewal reminders emailed before charging?"],
            }
        )

        responses = iter([p1_payload, p2_payload, p3_payload])
        captured_calls: list[dict[str, object]] = []

        def fake_post(self, url, headers=None, json=None):
            captured_calls.append({"url": url, "headers": headers, "json": json})
            content = next(responses)
            return httpx.Response(
                200,
                json={"choices": [{"message": {"content": content}}]},
            )

        with patch.object(httpx.Client, "post", fake_post):
            result = run_prompt_chain(policy, mode="openai", api_key="sk-test-fake", model="gpt-4o-mini")

        assert len(captured_calls) == 3
        assert captured_calls[0]["url"] == "https://api.openai.com/v1/chat/completions"
        assert captured_calls[0]["json"]["temperature"] == 0.1
        assert captured_calls[1]["json"]["temperature"] == 0.2
        assert captured_calls[2]["json"]["temperature"] == 0.0
        assert result["execution_mode"] == "openai_live"
        assert result["exact_quote_ratio"] == 1.0
        assert result["result"]["risk_flags"][0]["quote_match"] == "exact"


class TestFlaskEndpoints:
    def setup_method(self) -> None:
        self.client = app.test_client()

    def test_health_and_samples(self) -> None:
        health = self.client.get("/api/health")
        assert health.status_code == 200
        body = health.get_json()
        assert body["status"] == "ok"
        assert ".pdf" in body["supported_extensions"]

        samples = self.client.get("/api/samples")
        assert samples.status_code == 200
        assert len(samples.get_json()) == 10

    def test_analyze_endpoint_offline(self) -> None:
        resp = self.client.post(
            "/api/analyze",
            json={
                "policy_text": "Your subscription will automatically renew unless canceled 48 hours early. Disputes require binding individual arbitration.",
                "mode": "offline",
            },
        )
        assert resp.status_code == 200
        data = resp.get_json()
        assert data["execution_mode"] == "offline_fallback"
        assert len(data["result"]["risk_flags"]) >= 2

    def test_extract_and_analyze_file_endpoints(self) -> None:
        docx_bytes = _make_docx_bytes(
            ["By using DemoApp, all disputes must go through binding individual arbitration and fees are non-refundable."]
        )
        resp = self.client.post(
            "/api/analyze-file",
            data={
                "mode": "offline",
                "file": (io.BytesIO(docx_bytes), "demo.docx"),
            },
            content_type="multipart/form-data",
        )
        assert resp.status_code == 200
        data = resp.get_json()
        assert data["file"]["filename"] == "demo.docx"
        assert len(data["result"]["risk_flags"]) >= 1

    def test_vercel_entrypoint_exports_flask_app(self) -> None:
        from api.index import app as vercel_app

        client = vercel_app.test_client()
        assert client.get("/").status_code == 200
        assert client.get("/assets/css/style.css").status_code == 200
        assert client.get("/assets/js/app.js").status_code == 200

        resp = client.get("/api/health")
        assert resp.status_code == 200
        assert resp.get_json()["status"] == "ok"
