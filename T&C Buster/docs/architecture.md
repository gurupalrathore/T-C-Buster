# Architecture & Prompt Workflow Diagrams

These diagrams document the **T&C Buster (AI-Powered Terms and Conditions Simplifier, C18)** system architecture and 3-step prompt chaining pipeline.

## 1. Prompt Workflow (3-Step Chaining)

```mermaid
flowchart LR
    U["User Pastes Text or Uploads File"] --> Chunk["Paragraph Chunking & Validity Check"]
    Chunk --> P1["Prompt 1: Clause Extractor & Classifier (temp=0.1)"]
    P1 -->|"Consolidated Clause JSON"| P2["Prompt 2: Plain-Language Simplifier & Risk Flagger (temp=0.2)"]
    P2 -->|"Simplified Risks + Quoted Evidence"| P3["Prompt 3: Grounding Check & Human Check Formatter (temp=0.0)"]
    P3 -->|"Quote Verification + Validated JSON"| UI["Web UI + Inline Highlight Reader"]
```

## 2. Task Decomposition

```mermaid
flowchart TD
    Root["Simplify Terms / Privacy Policy"] --> T1["1. File Parsing & Input Hygiene"]
    Root --> T2["2. Thematic Clause Extraction (Chunked)"]
    Root --> T3["3. Risk Assessment & Plain-Language Rewrite"]
    Root --> T4["4. Grounding & Human Reading Verification"]
    T2 --> T2a["Data Collection & Tracking"]
    T2 --> T2b["Third-Party Sharing"]
    T2 --> T2c["Subscriptions & Auto-Renewal"]
    T2 --> T2d["Termination & Liability"]
    T4 --> T4a["Exact / Partial / Missing Quote Check"]
    T4 --> T4b["Inline Highlighting & Verification Checklist"]
```

## 3. System Architecture (OpenAI 3-Step Chain + Offline Fallback)

```mermaid
flowchart TD
    Browser["Web App (index.html + app.js)"] -->|"/api/extract-file"| Parser["File Parser (.txt, .md, .html, .docx, .pdf)"]
    Browser -->|"/api/analyze"| Server["Flask Backend (code/app_server.py)"]
    Server -->|"API Key Configured"| OpenAI["OpenAI / Compatible API (P1 -> P2 -> P3)"]
    Server -->|"No Key / Offline Mode"| Fallback["3-Stage Deterministic Fallback"]
    OpenAI --> Guard["Deterministic Quote Verifier"]
    Fallback --> Guard
    Guard --> Browser
```
