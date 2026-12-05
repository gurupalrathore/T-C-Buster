# T&C Buster — AI-Powered Terms and Conditions Simplifier (Problem C18)

> **Release Status:** `v1.0.0` — Live OpenAI 3-Step Prompt Chaining, Multi-Format Upload & Verification Release
> **Course:** SCSE4041 Prompt Engineering Mini Project

An accessible web application designed for ordinary users to paste or upload lengthy Terms of Service and Privacy Policies and receive a **plain-language summary**, **inline highlighted risky clauses**, **structured JSON / Markdown / PDF outputs**, and a **human accuracy verification checklist**.

---

## Core Capabilities

1. **Text Box & Multi-Format File Upload:** Paste policy text directly or drag-and-drop `.txt`, `.md`, `.html`, `.docx`, or `.pdf` documents (max 5 MB).
2. **3-Step OpenAI Prompt Chaining (`P1 → P2 → P3`):**
   - **Prompt 1 (`P1` — Clause Extractor):** Chunks long policies along paragraph boundaries and extracts verbatim clauses into 6 categories (`data_collection_and_tracking`, `third_party_sharing`, `subscriptions_and_billing`, `termination_and_suspension`, `liability_and_disputes`, `user_obligations`), rejecting non-policy inputs cleanly.
   - **Prompt 2 (`P2` — Plain-Language Simplifier & Risk Analyzer):** Rewrites obligations at an 8th-grade reading level, flags risky/unwanted clauses with `High` / `Medium` / `Low` severity, and preserves exact supporting quotes.
   - **Prompt 3 (`P3` — Grounding Check & Human Verification Formatter):** Audits quotes against the source policy (`exact` / `partial` / `missing`), adds targeted `human_check_prompt` instructions, and generates `questions_to_consider`.
   - **Offline Deterministic Fallback:** Automatically runs a 3-stage deterministic analyzer when no OpenAI API key is configured.
3. **Inline Highlight Reader & Human Verification:** Highlights all flagged clauses directly inside the source policy with severity colors (`R1`, `R2`, ...) and lets users verify each claim side-by-side or export `.md`, `.json`, or print-ready PDF reports.

---

## Repository Structure

```text
.
├── index.html                    # Main web UI (upload, paste, highlight reader, verification & export)
├── assets/
│   ├── css/style.css             # Styling & print-ready PDF styles
│   └── js/app.js                 # Frontend workflow, API client, inline highlighting & static fallback
├── code/
│   ├── app_server.py             # Flask server & REST API (/api/health, /api/samples, /api/extract-file, /api/analyze)
│   ├── prompt_chain.py           # OpenAI / OpenAI-compatible 3-step chain + chunking + offline fallback
│   ├── file_parser.py            # .txt, .md, .html, .docx, and .pdf text extraction
│   ├── chain_runner_template.py  # CLI/library wrapper for the 3-step prompt chain
│   └── evaluate_prompts.py       # 10-case rubric evaluator & v1/v2/v3 comparison runner
├── prompts/
│   ├── v1/baseline_prompt.md     # Milestone 1 baseline single prompt
│   ├── v2/structured_prompt.md   # Intermediate single-pass structured JSON prompt
│   └── final/                    # Final 3-step chained prompts (P1, P2, P3)
├── test-data/
│   ├── sample_policies.json      # 10 benchmark cases (6 Normal, 3 Edge, 1 Invalid)
│   └── evaluation_summary.json   # Latest automated evaluation metrics
├── tests/
│   └── test_tc_buster.py         # Pytest unit & integration tests
├── docs/
│   ├── architecture.md           # Workflow & system architecture Mermaid diagrams
│   └── evaluation_results.md     # Markdown evaluation report across all 10 cases
├── requirements.txt              # Python dependencies
├── .env.example                  # Sample environment variables (never commit .env)
└── CHANGELOG.md                  # Project progress log
```

---

## How to Run Locally

### 1. Install Dependencies
```bash
pip install -r requirements.txt
```

### 2. Configure OpenAI API Key (Optional)
Create a `.env` file (ignored by Git) or set environment variables, or paste a session key in the UI:
```bash
# Windows PowerShell
$env:OPENAI_API_KEY="sk-..."
$env:OPENAI_MODEL="gpt-4o-mini"
```
If no key is set, T&C Buster runs in **Offline 3-Step Deterministic Fallback** mode.

### 3. Start the Web Application
```bash
python code/app_server.py
```
Then open `http://127.0.0.1:8000` in your browser.

### 4. Deploy to Vercel (Full Stack with Flask Serverless Backend)
This repository uses Vercel's native Flask entrypoint (`app.py`, `pyproject.toml`, and `vercel.json`):
1. Push the repository root (`app.py`, `pyproject.toml`, `vercel.json`, `requirements.txt`, `index.html`, `assets/`, `code/`, `prompts/`, `test-data/`) to GitHub.
2. In **Vercel Project → Settings → Build & Deployment**, keep **Framework Preset** as **Flask** (or auto-detected), **Root Directory** empty / `.`, and **Output Directory** override **off**.
3. In **Vercel Project → Settings → Environment Variables**, optionally add:
   - `GEMINI_API_KEY` (free Google AI Studio key) and `GEMINI_MODEL=gemini-2.5-flash`, **or**
   - `OPENAI_API_KEY` / `OPENAI_BASE_URL` / `OPENAI_MODEL` (e.g., Groq or OpenAI).
   *(If left unset, visitors can still paste a session API key in the UI or use Offline Fallback.)*
4. Click **Deploy** (keep uploaded files under Vercel's ~4.5 MB serverless body limit).

### 5. Run Tests & Evaluation
```bash
python -m pytest -v
python code/evaluate_prompts.py --mode offline --write-report
```
