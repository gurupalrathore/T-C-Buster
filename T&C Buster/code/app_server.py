"""
Flask Backend & Static Web Server for T&C Buster (Problem C18).

Serves the web application at `/` and exposes:
  - GET  /api/health        -> server & OpenAI configuration status (never leaks keys)
  - GET  /api/samples       -> benchmark test cases from `test-data/sample_policies.json`
  - POST /api/extract-file  -> parse uploaded .txt, .md, .html, .docx, or .pdf policy file
  - POST /api/analyze       -> execute 3-step P1 -> P2 -> P3 prompt chain (OpenAI or offline)
  - POST /api/analyze-file  -> extract file text and run the 3-step prompt chain in one call
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from dotenv import load_dotenv
from flask import Flask, jsonify, request, send_from_directory
from flask_cors import CORS

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from code.file_parser import FileExtractionError, SUPPORTED_EXTENSIONS, extract_text_from_bytes
from code.prompt_chain import (
    DEFAULT_OPENAI_BASE_URL,
    DEFAULT_OPENAI_MODEL,
    PromptChainError,
    resolve_llm_config,
    run_prompt_chain,
)

PROJECT_ROOT = Path(__file__).resolve().parent.parent
load_dotenv(PROJECT_ROOT / ".env", override=False)

app = Flask(__name__, static_folder=None)
CORS(app)


@app.get("/")
def serve_index():
    return send_from_directory(PROJECT_ROOT, "index.html")


@app.get("/assets/<path:filename>")
def serve_assets(filename: str):
    return send_from_directory(PROJECT_ROOT / "assets", filename)


@app.get("/test-data/<path:filename>")
def serve_test_data(filename: str):
    return send_from_directory(PROJECT_ROOT / "test-data", filename)


@app.get("/api/health")
def health_check():
    config = resolve_llm_config()
    return jsonify(
        {
            "status": "ok",
            "env_api_key_configured": bool(config["api_key"]),
            "default_provider": config["provider"],
            "default_model": config["model"] or DEFAULT_OPENAI_MODEL,
            "default_base_url": config["base_url"] or DEFAULT_OPENAI_BASE_URL,
            "supported_extensions": list(SUPPORTED_EXTENSIONS),
        }
    )


@app.get("/api/samples")
def get_samples():
    samples_path = PROJECT_ROOT / "test-data" / "sample_policies.json"
    return jsonify(json.loads(samples_path.read_text(encoding="utf-8")))


@app.post("/api/extract-file")
def extract_file():
    uploaded = request.files.get("file")
    if uploaded is None:
        return jsonify({"detail": "Missing file upload field 'file'."}), 400
    raw_bytes = uploaded.read()
    try:
        result = extract_text_from_bytes(uploaded.filename or "upload.txt", raw_bytes)
        return jsonify(result)
    except FileExtractionError as exc:
        return jsonify({"detail": str(exc)}), 400


@app.post("/api/analyze")
def analyze_policy():
    payload = request.get_json(silent=True) or {}
    policy_text = str(payload.get("policy_text") or "")
    if not policy_text.strip():
        return jsonify({"detail": "policy_text is required."}), 400

    mode = str(payload.get("mode") or "auto")
    if mode not in ("auto", "live", "openai", "gemini", "offline"):
        return jsonify({"detail": "mode must be one of: auto, live, openai, gemini, offline."}), 400

    api_key = request.headers.get("X-LLM-Api-Key") or request.headers.get("X-OpenAI-Api-Key")
    try:
        output = run_prompt_chain(
            policy_text,
            mode=mode,
            provider=payload.get("provider"),
            api_key=api_key,
            base_url=payload.get("base_url"),
            model=payload.get("model"),
        )
        return jsonify(output)
    except PromptChainError as exc:
        return jsonify({"detail": str(exc)}), 502


@app.post("/api/analyze-file")
def analyze_file():
    uploaded = request.files.get("file")
    if uploaded is None:
        return jsonify({"detail": "Missing file upload field 'file'."}), 400

    mode = str(request.form.get("mode") or "auto")
    if mode not in ("auto", "live", "openai", "gemini", "offline"):
        return jsonify({"detail": "mode must be one of: auto, live, openai, gemini, offline."}), 400

    raw_bytes = uploaded.read()
    try:
        extracted = extract_text_from_bytes(uploaded.filename or "upload.txt", raw_bytes)
    except FileExtractionError as exc:
        return jsonify({"detail": str(exc)}), 400

    api_key = request.headers.get("X-LLM-Api-Key") or request.headers.get("X-OpenAI-Api-Key")
    try:
        analysis = run_prompt_chain(
            str(extracted["text"]),
            mode=mode,
            provider=request.form.get("provider"),
            api_key=api_key,
            base_url=request.form.get("base_url"),
            model=request.form.get("model"),
        )
    except PromptChainError as exc:
        return jsonify({"detail": str(exc)}), 502

    return jsonify(
        {
            "file": {
                "filename": extracted["filename"],
                "extension": extracted["extension"],
                "char_count": extracted["char_count"],
                "extractor": extracted["extractor"],
            },
            "policy_text": extracted["text"],
            **analysis,
        }
    )


if __name__ == "__main__":
    print("Starting T&C Buster server at http://127.0.0.1:8000 ...")
    app.run(host="127.0.0.1", port=8000, debug=False)
