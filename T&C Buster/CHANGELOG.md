# Changelog

All notable progress across milestones is documented in this file.

## [1.0.0] - 2026-12-05
### Added
- **Multi-Format Policy Upload (`code/file_parser.py`):** Added drag-and-drop and file picker support for `.txt`, `.md`, `.html`/`.htm`, `.docx`, and `.pdf` policy documents.
- **OpenAI 3-Step Prompt Chaining Backend (`code/prompt_chain.py`, `code/app_server.py`):** Implemented Flask REST endpoints (`/api/health`, `/api/samples`, `/api/extract-file`, `/api/analyze`, `/api/analyze-file`) executing `P1 → P2 → P3` against OpenAI / OpenAI-compatible APIs with paragraph chunking for long policies and a 3-stage offline deterministic fallback.
- **Inline Risk Highlighting & Export (`index.html`, `assets/js/app.js`, `assets/css/style.css`):** Highlight Reader now highlights all flagged clauses inline with severity badges, alongside a Prompt Chain Trace tab and `.md` / `.json` / Print-PDF export.
- **10-Case Benchmark & Evaluation Suite (`test-data/sample_policies.json`, `code/evaluate_prompts.py`, `tests/test_tc_buster.py`):** Expanded dataset to 10 cases (6 Normal, 3 Edge, 1 Invalid), added rubric-based evaluation reporting (`docs/evaluation_results.md`), and added automated pytest coverage.

## [0.1.0-alpha] - 2026-11-24
### Added
- Initial repository structure aligned with SCSE4041 Milestone 2 guidelines (`prompts/`, `code/`, `test-data/`, `docs/`, `README.md`, `CHANGELOG.md`).
- Deployed placeholder static web application (`index.html`, `assets/css/style.css`, `assets/js/app.js`).
- Added prompt iteration history (`prompts/v1/baseline_prompt.md`, `prompts/v2/structured_prompt.md`, `prompts/final/p1..p3`).
- Added `code/chain_runner_template.py` and Mermaid architecture diagrams in `docs/architecture.md`.

## [0.0.1] - Milestone 1
### Added
- Defined Problem C18: *AI-Powered Terms and Conditions Simplifier*.
- Authored initial single-step baseline prompt (`v1`) and illustrative output.
