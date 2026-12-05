/* T&C Buster v1.0 Web Application
 * Features:
 *  1) File upload (.txt, .md, .html, .docx, .pdf) + text input
 *  2) Live OpenAI 3-Step Prompt Chaining (P1 -> P2 -> P3) via FastAPI backend + offline fallback
 *  3) Inline severity highlighting of all flagged clauses in the Highlight Reader
 *  4) Human Reading Verification checklist & Markdown / JSON / PDF export
 */

const EMBEDDED_SAMPLES = {
  T01: {
    id: "T01",
    type: "Normal",
    title: "Social Photo App Privacy & Terms",
    policy_text:
      "Welcome to SnapCircle. By creating an account, you agree to be at least 13 years old and responsible for keeping your password confidential. We collect your name, email address, device identifiers, precise GPS location when the app is active, and contacts if you enable friend discovery. We may share aggregated or personally identifiable usage data with third-party advertising networks, analytics vendors, and affiliated companies to deliver personalized ads. By uploading photos or videos, you grant SnapCircle a worldwide, royalty-free, sublicensable license to host, display, modify, and distribute your content across partner platforms. SnapCircle reserves the right to suspend or terminate your account at any time, with or without notice, if we believe you violated these terms. Any disputes arising from these terms shall be resolved exclusively through binding individual arbitration, and you waive your right to participate in a class-action lawsuit."
  },
  T02: {
    id: "T02",
    type: "Normal",
    title: "Cloud SaaS Subscription Terms",
    policy_text:
      "CloudNotes Pro offers a 7-day free trial followed by a paid monthly or annual subscription. Unless you cancel at least 48 hours before the end of your current billing period, your subscription will automatically renew at the then-current rate, and your stored payment method will be charged automatically. Subscription fees are non-refundable once a billing cycle begins, except where required by local law. We reserve the right to modify subscription pricing upon 15 days' notice posted within your account settings. Upon cancellation, your workspace enters read-only mode, and stored files may be permanently deleted 30 days after account closure. We use automated telemetry to monitor feature usage and improve service reliability."
  },
  T03: {
    id: "T03",
    type: "Edge",
    title: "Minimal Ambiguous Clause (Edge Case)",
    policy_text:
      "By using QuickDrop, you allow us to process your uploaded files and share necessary metadata with service partners as needed. We may update these rules whenever necessary."
  },
  T04: {
    id: "T04",
    type: "Invalid",
    title: "Non-Policy Input (Invalid Case)",
    policy_text: "Hey can you write a Python script for bubble sort?"
  }
};

const PROMPT_DOCS = {
  p1: `PROMPT P1 (Final) — Clause Extractor & Classifier
Temperature: 0.1 | Output: JSON

System:
You are a precise legal text segmenter. Extract verbatim clauses from the user's policy without paraphrasing or summarizing. Preserve exact wording in quotes so downstream human verification remains accurate. Respond with valid JSON only.

User Template:
Read the policy text below and extract verbatim clauses into categories:
- data_collection_and_tracking
- third_party_sharing
- subscriptions_and_billing
- termination_and_suspension
- liability_and_disputes
- user_obligations

Policy text:
{policy_text}`,

  p2: `PROMPT P2 (Final) — Plain-Language Simplifier & Risk Analyzer
Temperature: 0.2 | Output: JSON

System:
You explain legal clauses to ordinary readers at an 8th-grade reading level. Never give formal legal advice, never exaggerate, and never alter the quoted evidence passed from Step 1. Output valid JSON only.

User Template:
Using ONLY {extracted_clauses_json} from Step 1:
1. Write a 3-4 sentence plain-language summary.
2. List key user obligations.
3. Flag risky or surprising clauses with severity (High/Medium/Low), everyday explanation, and exact supporting_quote.`,

  p3: `PROMPT P3 (Final) — Grounding Check & Human Verification Formatter
Temperature: 0.0 | Output: UI-Ready JSON

System:
You are an accuracy auditor. Compare the simplified analysis against {policy_text}. Flag any claim whose supporting_quote does not appear verbatim. Output valid JSON only.

User Template:
For each risk flag in {step2_analysis_json}:
- Set quote_match: "exact" | "partial" | "missing"
- Add 1 concrete human_check_prompt for the reader
- Generate 3-5 questions_to_consider tailored to missing or ambiguous details.`,

  v2: `PROMPT v2 — Single-Pass Structured JSON (Superseded)
Temperature: 0.2 | Output: JSON

System:
You are a legal-literacy assistant helping ordinary users understand Terms of Service and Privacy Policies. You do not provide legal advice. Never invent facts not present in the source text. Output valid JSON only.

Observed Limitation:
On multi-paragraph policies (>1,500 words), extraction and simplification in a single prompt still risked altering supporting_quote strings.`,

  v1: `PROMPT v1 — Milestone 1 Baseline (Superseded)

You are an assistant that simplifies terms of service and privacy policies for ordinary users. Analyze the policy text provided below.
1. Summarize the policy in simple English.
2. Identify clauses concerning personal data collection, sharing, subscriptions, automatic renewals, and account termination.
3. Flag potentially risky or unclear clauses and explain why they matter.
4. Quote the relevant text as evidence.
5. Do not invent facts or provide definitive legal advice.

Return the results under these headings: Summary, Key Obligations, Potential Risks, Evidence, and Questions to Consider.`
};

// DOM Elements
const policyInput = document.getElementById("policy-input");
const readerView = document.getElementById("reader-view");
const editView = document.getElementById("edit-view");
const charCount = document.getElementById("char-count");
const modeIndicator = document.getElementById("mode-indicator");
const cardsView = document.getElementById("cards-view");
const jsonView = document.getElementById("json-view");
const traceView = document.getElementById("trace-view");
const verificationCount = document.getElementById("verification-count");
const verificationProgress = document.getElementById("verification-progress");
const promptPreview = document.getElementById("prompt-preview");
const errorBanner = document.getElementById("error-banner");

const tabEdit = document.getElementById("tab-edit");
const tabReader = document.getElementById("tab-reader");
const tabCards = document.getElementById("tab-cards");
const tabJson = document.getElementById("tab-json");
const tabTrace = document.getElementById("tab-trace");

const sampleSelect = document.getElementById("sample-select");
const providerSelect = document.getElementById("provider-select");
const modeSelect = document.getElementById("mode-select");
const modelInput = document.getElementById("model-input");
const apiKeyInput = document.getElementById("api-key-input");

const PROVIDER_PRESETS = {
  default: { provider: null, baseUrl: null, model: "gpt-4o-mini", keyPlaceholder: "Uses server GEMINI_API_KEY / OPENAI_API_KEY if blank" },
  gemini: { provider: "gemini", baseUrl: null, model: "gemini-2.5-flash", keyPlaceholder: "Paste free Google AI Studio Gemini key (AIza...)" },
  groq: { provider: "openai", baseUrl: "https://api.groq.com/openai/v1", model: "llama-3.3-70b-versatile", keyPlaceholder: "Paste free Groq key (gsk_...)" },
  ollama: { provider: "openai", baseUrl: "http://localhost:11434/v1", model: "llama3.2", keyPlaceholder: "Enter 'ollama' (no real key needed)" },
  openrouter: { provider: "openai", baseUrl: "https://openrouter.ai/api/v1", model: "meta-llama/llama-3.3-70b-instruct:free", keyPlaceholder: "Paste free OpenRouter key (sk-or-...)" },
  openai: { provider: "openai", baseUrl: "https://api.openai.com/v1", model: "gpt-4o-mini", keyPlaceholder: "Paste OpenAI key (sk-...)" }
};
const analyzeBtn = document.getElementById("analyze-btn");
const uploadZone = document.getElementById("upload-zone");
const fileInput = document.getElementById("policy-file-input");
const uploadStatus = document.getElementById("upload-status");
const backendStatusBadge = document.getElementById("backend-status-badge");
const backendStatusText = document.getElementById("backend-status-text");

const DEFAULT_UPLOAD_PROMPT =
  "Drag & drop or choose .txt, .md, .html, .docx, or .pdf (max 5 MB)";

let backendAvailable = false;
let sampleCatalog = { ...EMBEDDED_SAMPLES };
let currentOutput = null;
let currentTrace = null;
let currentSourceText = "";
let verifiedSet = new Set();

function escapeHtml(text) {
  return String(text)
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
}

function normalizeChar(ch) {
  switch (ch) {
    case "\u201c":
    case "\u201d":
    case "\u201e":
    case "\u201f":
      return '"';
    case "\u2018":
    case "\u2019":
    case "\u201a":
    case "\u201b":
      return "'";
    case "\u2013":
    case "\u2014":
    case "\u2212":
      return "-";
    case "\u00a0":
      return " ";
    default:
      return ch.toLowerCase();
  }
}

function normalizeSpace(text) {
  let out = "";
  let inSpace = true;
  for (const rawCh of String(text)) {
    const ch = normalizeChar(rawCh);
    if (/\s/.test(ch)) {
      if (!inSpace && out.length > 0) {
        out += " ";
        inSpace = true;
      }
    } else {
      out += ch;
      inSpace = false;
    }
  }
  return out.trim();
}

function buildNormalizedSourceIndex(sourceText) {
  const starts = [];
  const ends = [];
  let norm = "";
  let inSpace = true;

  for (let i = 0; i < sourceText.length; i += 1) {
    const ch = normalizeChar(sourceText[i]);
    if (/\s/.test(ch)) {
      if (!inSpace && norm.length > 0) {
        starts.push(i);
        ends.push(i + 1);
        norm += " ";
        inSpace = true;
      } else if (inSpace && ends.length > 0) {
        ends[ends.length - 1] = i + 1;
      }
    } else {
      starts.push(i);
      ends.push(i + 1);
      norm += ch;
      inSpace = false;
    }
  }

  return { text: norm.trimEnd(), starts, ends };
}

function findQuoteSpanInSource(sourceText, normIndex, quote) {
  const rawQuote = String(quote || "").trim().replace(/^["'\u201c\u201d]+|["'\u201c\u201d]+$/g, "");
  if (!rawQuote || !sourceText) return null;

  // 1. Fast direct match (case-insensitive)
  const directIdx = sourceText.toLowerCase().indexOf(rawQuote.toLowerCase());
  if (directIdx !== -1) {
    return { start: directIdx, end: directIdx + rawQuote.length, matchType: "exact" };
  }

  // 2. Whitespace- & smart-punctuation-normalized match mapped back to exact source offsets
  const normQuote = normalizeSpace(rawQuote);
  if (!normQuote) return null;

  const normIdx = normIndex.text.indexOf(normQuote);
  if (normIdx !== -1 && normIdx + normQuote.length - 1 < normIndex.ends.length) {
    return {
      start: normIndex.starts[normIdx],
      end: normIndex.ends[normIdx + normQuote.length - 1],
      matchType: "exact"
    };
  }

  // 3. Fallback for ellipsis ("...") or partially altered quotes: locate longest matching segment
  const minSegmentLen = normQuote.length < 24 ? 10 : 18;
  const segments = normQuote
    .split(/\.{3,}|\u2026|[;.]|,\s+/)
    .map((s) => s.trim())
    .filter((s) => s.length >= minSegmentLen)
    .sort((a, b) => b.length - a.length);

  for (const seg of segments) {
    const segIdx = normIndex.text.indexOf(seg);
    if (segIdx !== -1 && segIdx + seg.length - 1 < normIndex.ends.length) {
      return {
        start: normIndex.starts[segIdx],
        end: normIndex.ends[segIdx + seg.length - 1],
        matchType: "partial"
      };
    }
  }

  return null;
}

function checkQuoteMatch(sourceText, quote, normIndex = null) {
  if (!quote) return "missing";
  const index = normIndex || buildNormalizedSourceIndex(sourceText);
  const found = findQuoteSpanInSource(sourceText, index, quote);
  return found ? found.matchType : "missing";
}

function showError(message) {
  if (!message) {
    errorBanner.textContent = "";
    errorBanner.classList.add("hidden");
    return;
  }
  errorBanner.textContent = message;
  errorBanner.classList.remove("hidden");
}

function setPipelineState(step) {
  const steps = ["pipe-p1", "pipe-p2", "pipe-p3", "pipe-human"];
  steps.forEach((id, idx) => {
    const el = document.getElementById(id);
    if (!el) return;
    el.classList.remove("is-active", "is-complete");
    if (step === "done") {
      el.classList.add("is-complete");
    } else if (idx === step) {
      el.classList.add("is-active");
    } else if (idx < step) {
      el.classList.add("is-complete");
    }
  });
}

function switchInputTab(mode, skipRender = false) {
  const showReader = mode === "reader";
  editView.classList.toggle("hidden", showReader);
  readerView.classList.toggle("hidden", !showReader);
  tabEdit.classList.toggle("is-active", !showReader);
  tabReader.classList.toggle("is-active", showReader);
  tabEdit.setAttribute("aria-selected", String(!showReader));
  tabReader.setAttribute("aria-selected", String(showReader));
  if (showReader && !skipRender) {
    renderAllHighlightsInReader(null);
  }
}

function switchOutputTab(mode) {
  cardsView.classList.toggle("hidden", mode !== "cards");
  jsonView.classList.toggle("hidden", mode !== "json");
  traceView.classList.toggle("hidden", mode !== "trace");
  tabCards.classList.toggle("is-active", mode === "cards");
  tabJson.classList.toggle("is-active", mode === "json");
  tabTrace.classList.toggle("is-active", mode === "trace");
  tabCards.setAttribute("aria-selected", String(mode === "cards"));
  tabJson.setAttribute("aria-selected", String(mode === "json"));
  tabTrace.setAttribute("aria-selected", String(mode === "trace"));
}

function scrollHighlightIntoView(markEl) {
  if (!markEl) return;
  requestAnimationFrame(() => {
    const containerRect = readerView.getBoundingClientRect();
    const markRect = markEl.getBoundingClientRect();
    const offsetInside = markRect.top - containerRect.top + readerView.scrollTop;
    const targetTop = Math.max(0, offsetInside - readerView.clientHeight / 2 + markRect.height / 2);
    readerView.scrollTo({ top: targetTop, behavior: "smooth" });
    markEl.scrollIntoView({ behavior: "smooth", block: "nearest" });
  });
}

function renderAllHighlightsInReader(focusedFlagId = null) {
  const text = policyInput.value;
  const flags = currentOutput?.risk_flags || [];

  if (!text) {
    readerView.textContent = "";
    tabReader.textContent = "Highlight Reader";
    return false;
  }
  if (flags.length === 0) {
    readerView.textContent = text;
    tabReader.textContent = "Highlight Reader";
    return false;
  }

  // Locate spans using whitespace/punctuation-tolerant index mapping.
  // If focusedFlagId is set, resolve it first so overlapping clauses never hide the clicked target.
  const normIndex = buildNormalizedSourceIndex(text);
  const orderedFlags = focusedFlagId
    ? [...flags].sort((a, b) => (a.id === focusedFlagId ? -1 : b.id === focusedFlagId ? 1 : 0))
    : flags;

  const spans = [];
  orderedFlags.forEach((flag) => {
    const found = findQuoteSpanInSource(text, normIndex, flag.supporting_quote);
    if (!found) return;
    const overlaps = spans.some((s) => !(found.end <= s.start || found.start >= s.end));
    if (!overlaps) {
      spans.push({
        start: found.start,
        end: found.end,
        id: flag.id,
        severity: (flag.severity || "Medium").toLowerCase(),
        title: flag.title
      });
    }
  });

  if (spans.length === 0) {
    readerView.textContent = text;
    tabReader.textContent = "Highlight Reader";
    return false;
  }

  spans.sort((a, b) => a.start - b.start);
  const htmlParts = [];
  let cursor = 0;
  spans.forEach((span) => {
    htmlParts.push(escapeHtml(text.slice(cursor, span.start)));
    const focusedClass = span.id === focusedFlagId ? " is-focused" : "";
    const focusAttr = span.id === focusedFlagId ? ' id="active-highlight"' : "";
    const sevClass = `quote-${span.severity}`;
    htmlParts.push(
      `<mark class="quote-highlight ${sevClass}${focusedClass}"${focusAttr} title="${escapeHtml(span.title)}"><span class="highlight-badge">${escapeHtml(span.id)}</span>${escapeHtml(text.slice(span.start, span.end))}</mark>`
    );
    cursor = span.end;
  });
  htmlParts.push(escapeHtml(text.slice(cursor)));
  readerView.innerHTML = htmlParts.join("");

  tabReader.textContent = `Highlight Reader (${spans.length})`;

  if (focusedFlagId) {
    const markEl = document.getElementById("active-highlight");
    if (markEl) {
      scrollHighlightIntoView(markEl);
      return true;
    }
  }
  return false;
}

function highlightQuoteInReader(flagId, quote) {
  showError("");
  switchInputTab("reader", true);
  const focused = renderAllHighlightsInReader(flagId);
  if (focused) return;

  const text = policyInput.value;
  const normIndex = buildNormalizedSourceIndex(text);
  const found = findQuoteSpanInSource(text, normIndex, quote);
  if (found) {
    const before = escapeHtml(text.slice(0, found.start));
    const match = escapeHtml(text.slice(found.start, found.end));
    const after = escapeHtml(text.slice(found.end));
    readerView.innerHTML = `${before}<mark class="quote-highlight is-focused" id="active-highlight">${match}</mark>${after}`;
    scrollHighlightIntoView(document.getElementById("active-highlight"));
  } else {
    showError(`Could not locate an exact substring for ${flagId} in the current source text. Please check the text manually.`);
  }
}

function updateVerificationProgress() {
  const total = currentOutput?.risk_flags?.length || 0;
  const done = verifiedSet.size;
  verificationCount.textContent =
    total === 0 ? "No risk clauses to verify" : `${done} of ${total} risk clauses verified`;
  const pct = total === 0 ? 0 : Math.round((done / total) * 100);
  verificationProgress.style.width = `${pct}%`;
}

function renderOutput(data, sourceText, trace = null) {
  verifiedSet = new Set();
  currentSourceText = sourceText;
  currentTrace = trace;

  const normIndex = buildNormalizedSourceIndex(sourceText);
  const enrichedFlags = (data.risk_flags || []).map((flag, idx) => ({
    ...flag,
    id: flag.id || `R${idx + 1}`,
    quote_match: flag.quote_match || checkQuoteMatch(sourceText, flag.supporting_quote, normIndex)
  }));

  currentOutput = {
    ...data,
    risk_flags: enrichedFlags,
    disclaimer:
      data.disclaimer ||
      "Informational plain-language summary only; not legal advice. Verify highlighted quotes directly."
  };

  jsonView.textContent = JSON.stringify(currentOutput, null, 2);
  traceView.textContent = trace
    ? JSON.stringify(trace, null, 2)
    : "Chain trace is populated when running the 3-step analyzer.";

  const obligationsHtml =
    (currentOutput.key_obligations || []).length > 0
      ? `<ul>${currentOutput.key_obligations.map((item) => `<li>${escapeHtml(item)}</li>`).join("")}</ul>`
      : `<p class="muted">No user obligations extracted.</p>`;

  const risksHtml =
    enrichedFlags.length > 0
      ? `<div class="risk-list">${enrichedFlags
          .map((flag) => {
            const sevClass = `sev-${(flag.severity || "Medium").toLowerCase()}`;
            const matchText =
              flag.quote_match === "exact"
                ? "Quote check: Exact match in source"
                : flag.quote_match === "partial"
                ? "Quote check: Partial match — verify manually"
                : "Quote check: Verify manually";
            return `
              <article class="risk-card ${sevClass}">
                <div class="risk-top">
                  <span class="risk-title">${escapeHtml(flag.id)} · ${escapeHtml(flag.title)}</span>
                  <span class="sev-badge">${escapeHtml(flag.severity)} · ${escapeHtml(flag.category)}</span>
                </div>
                <p>${escapeHtml(flag.why_it_matters)}</p>
                <blockquote class="quote-box">“${escapeHtml(flag.supporting_quote)}”</blockquote>
                <p class="small-label muted"><strong>Human check:</strong> ${escapeHtml(flag.human_check_prompt)} (${matchText})</p>
                <div class="risk-actions">
                  <label class="verify-check">
                    <input type="checkbox" data-verify-id="${escapeHtml(flag.id)}" />
                    <span>I verified this clause</span>
                  </label>
                  <button
                    type="button"
                    class="locate-btn"
                    data-flag-id="${escapeHtml(flag.id)}"
                    data-locate-quote="${escapeHtml(flag.supporting_quote)}"
                  >
                    Locate Quote in Policy
                  </button>
                </div>
              </article>`;
          })
          .join("")}</div>`
      : `<p class="muted">No risk flags returned for this input.</p>`;

  const questionsHtml =
    (currentOutput.questions_to_consider || []).length > 0
      ? `<ul>${currentOutput.questions_to_consider.map((q) => `<li>${escapeHtml(q)}</li>`).join("")}</ul>`
      : `<p class="muted">None.</p>`;

  cardsView.innerHTML = `
    <section class="result-block">
      <h4>Plain-Language Summary</h4>
      <p>${escapeHtml(currentOutput.summary || "")}</p>
    </section>
    <section class="result-block">
      <h4>Key Obligations</h4>
      ${obligationsHtml}
    </section>
    <section class="result-block">
      <h4>Risk Flags &amp; Evidence</h4>
      ${risksHtml}
    </section>
    <section class="result-block">
      <h4>Questions to Consider</h4>
      ${questionsHtml}
    </section>
  `;

  cardsView.querySelectorAll("input[data-verify-id]").forEach((cb) => {
    cb.addEventListener("change", (e) => {
      const id = e.target.getAttribute("data-verify-id");
      if (e.target.checked) verifiedSet.add(id);
      else verifiedSet.delete(id);
      updateVerificationProgress();
    });
  });

  cardsView.querySelectorAll("button[data-locate-quote]").forEach((btn) => {
    btn.addEventListener("click", (e) => {
      const flagId = e.currentTarget.getAttribute("data-flag-id");
      const quote = e.currentTarget.getAttribute("data-locate-quote");
      highlightQuoteInReader(flagId, quote);
    });
  });

  renderAllHighlightsInReader(null);
  updateVerificationProgress();
}

function buildClientFallback(rawText) {
  const trimmed = rawText.trim();
  const legalHints = /(terms|privacy|policy|collect|data|personal|cookies|subscribe|renewal|cancel|terminate|arbitration|liability|account|consent|third[- ]party|license|biometric|refund|metadata|service partner|by using)/i;

  if (trimmed.length < 40 || !legalHints.test(trimmed)) {
    return {
      execution_mode: "client_static_fallback",
      model: "browser-heuristic",
      chunk_count: 1,
      chain_trace: null,
      result: {
        is_valid_policy: false,
        summary:
          "This input looks too short or does not contain recognizable Terms of Service or Privacy Policy language.",
        key_obligations: [],
        risk_flags: [],
        questions_to_consider: [
          "Paste or upload a Terms of Service or Privacy Policy mentioning data use, accounts, billing, or legal terms."
        ]
      }
    };
  }

  const sentences = trimmed
    .split(/(?<=[.!?])\s+/)
    .map((s) => s.trim())
    .filter(Boolean);

  const rules = [
    {
      pattern: /(personally identifiable.*third[- ]party|advertis\w* network|monetiz|service partner|wellness partner)/i,
      title: "Third-Party Data Sharing or Monetization",
      category: "Data Sharing",
      severity: "High",
      why: "Detected language mentioning sharing or monetizing data with external partners or advertisers.",
      check: "Confirm exactly which data is shared and whether you can opt out."
    },
    {
      pattern: /(auto[- ]?renew|automatically renew|non[- ]?refundable|restocking fee|inactivity fee)/i,
      title: "Billing, Fees, or Auto-Renewal Terms",
      category: "Subscriptions",
      severity: "High",
      why: "Detected billing, fee, or automatic renewal phrasing that can lead to unexpected charges.",
      check: "Check the cancellation deadline and refund policy."
    },
    {
      pattern: /(terminat|suspend|without notice|permanently deleted|whenever necessary)/i,
      title: "Account Termination or Unilateral Changes",
      category: "Termination",
      severity: "Medium",
      why: "Detected language allowing suspension, unilateral rule updates, or data deletion.",
      check: "Look for notice periods and ways to export your data."
    },
    {
      pattern: /(arbitration|class[- ]action|waive|not liable|maximum liability|indemnif)/i,
      title: "Dispute or Liability Limitation",
      category: "Liability",
      severity: "High",
      why: "Detected terms that restrict court lawsuits or cap provider liability.",
      check: "Check whether small-claims court or opt-outs are allowed."
    }
  ];

  const flags = [];
  rules.forEach((rule) => {
    const matchSentence = sentences.find((s) => rule.pattern.test(s));
    if (matchSentence) {
      flags.push({
        id: `R${flags.length + 1}`,
        title: rule.title,
        category: rule.category,
        severity: rule.severity,
        why_it_matters: rule.why,
        supporting_quote: matchSentence,
        human_check_prompt: rule.check
      });
    }
  });

  return {
    execution_mode: "client_static_fallback",
    model: "browser-heuristic",
    chunk_count: 1,
    chain_trace: null,
    result: {
      is_valid_policy: true,
      summary:
        flags.length > 0
          ? `Static browser preview scanned ${sentences.length} sentence(s) and highlighted ${flags.length} clause(s). Run the FastAPI backend for full OpenAI 3-step chaining.`
          : `Static browser preview scanned ${sentences.length} sentence(s). No common risk keywords triggered automatically.`,
      key_obligations: ["Review highlighted excerpts directly against the original text."],
      risk_flags: flags,
      questions_to_consider: [
        "Are data retention timelines and opt-out steps clearly stated?",
        "How do you delete your account or export your data?"
      ]
    }
  };
}

async function analyzeCurrentPolicy() {
  const text = policyInput.value.trim();
  showError("");
  if (!text) {
    showError("Please paste policy text or upload a document first.");
    return;
  }

  analyzeBtn.disabled = true;
  analyzeBtn.textContent = "Running 3-Step Chain…";
  setPipelineState(0);

  try {
    if (backendAvailable) {
      const headers = { "Content-Type": "application/json" };
      const sessionKey = apiKeyInput.value.trim();
      if (sessionKey) {
        headers["X-OpenAI-Api-Key"] = sessionKey;
      }
      const preset = PROVIDER_PRESETS[providerSelect.value] || PROVIDER_PRESETS.default;
      const bodyPayload = {
        policy_text: policyInput.value,
        mode: modeSelect.value,
        model: modelInput.value.trim() || preset.model
      };
      if (preset.provider) {
        bodyPayload.provider = preset.provider;
      }
      if (preset.baseUrl) {
        bodyPayload.base_url = preset.baseUrl;
      }

      setPipelineState(1);
      const response = await fetch("/api/analyze", {
        method: "POST",
        headers,
        body: JSON.stringify(bodyPayload)
      });
      setPipelineState(2);
      const data = await response.json();
      if (!response.ok) {
        throw new Error(data.detail || `Server returned ${response.status}`);
      }
      const modeLabel =
        data.execution_mode === "gemini_live"
          ? `Live Gemini 3-step chain (${data.model}, ${data.chunk_count} chunk(s), exact quote ratio ${Math.round((data.exact_quote_ratio || 0) * 100)}%)`
          : data.execution_mode === "openai_live"
          ? `Live LLM 3-step chain (${data.model}, ${data.chunk_count} chunk(s), exact quote ratio ${Math.round((data.exact_quote_ratio || 0) * 100)}%)`
          : `Offline 3-step deterministic fallback (${data.chunk_count} chunk(s), exact quote ratio ${Math.round((data.exact_quote_ratio || 0) * 100)}%)`;
      modeIndicator.textContent = modeLabel;
      renderOutput(data.result, policyInput.value, data.chain_trace);
      setPipelineState("done");
    } else {
      const fallback = buildClientFallback(text);
      modeIndicator.textContent = "Static browser fallback (start local Python server for OpenAI + PDF/DOCX uploads)";
      renderOutput(fallback.result, policyInput.value, fallback.chain_trace);
      setPipelineState("done");
    }
  } catch (err) {
    showError(err.message || "Analysis failed.");
    setPipelineState("done");
  } finally {
    analyzeBtn.disabled = false;
    analyzeBtn.textContent = "Simplify & Flag Risks";
  }
}

async function handleUploadedFile(file) {
  if (!file) return;
  showError("");
  uploadStatus.textContent = `Reading ${file.name}…`;

  if (backendAvailable) {
    const formData = new FormData();
    formData.append("file", file);
    try {
      const response = await fetch("/api/extract-file", { method: "POST", body: formData });
      const data = await response.json();
      if (!response.ok) {
        throw new Error(data.detail || "Failed to extract uploaded file.");
      }
      policyInput.value = data.text;
      updateCharCount();
      switchInputTab("edit");
      uploadStatus.textContent = `Loaded ${data.filename} (${data.char_count} chars via ${data.extractor})`;
      await analyzeCurrentPolicy();
    } catch (err) {
      uploadStatus.textContent = `Upload failed: ${file.name}`;
      showError(err.message || "Could not read uploaded file.");
    }
    return;
  }

  // Static client-side fallback for .txt / .md / .html
  const ext = file.name.split(".").pop().toLowerCase();
  if (!["txt", "md", "html", "htm"].includes(ext)) {
    uploadStatus.textContent = `Cannot parse .${ext} without backend`;
    showError("PDF and DOCX parsing require the local Python server (python code/app_server.py). Plain .txt/.md/.html work offline.");
    return;
  }

  const rawText = await file.text();
  let cleaned = rawText;
  if (ext === "html" || ext === "htm") {
    const doc = new DOMParser().parseFromString(rawText, "text/html");
    doc.querySelectorAll("script, style, noscript").forEach((n) => n.remove());
    cleaned = (doc.body?.textContent || "").replace(/\s+/g, " ").trim();
  }
  policyInput.value = cleaned;
  updateCharCount();
  uploadStatus.textContent = `Loaded ${file.name} (${cleaned.length} chars in browser)`;
  await analyzeCurrentPolicy();
}

function updateCharCount() {
  charCount.textContent = `${policyInput.value.length} characters`;
}

async function loadSample(sampleKey) {
  const sample = sampleCatalog[sampleKey];
  if (!sample) return;
  showError("");
  policyInput.value = sample.policy_text;
  updateCharCount();
  switchInputTab("edit");
  uploadStatus.textContent = DEFAULT_UPLOAD_PROMPT;

  document.querySelectorAll(".sample-pills .pill-btn").forEach((btn) => {
    btn.classList.toggle("is-active", btn.getAttribute("data-sample") === sampleKey);
  });
  if (sampleSelect.value !== sampleKey) {
    sampleSelect.value = sampleKey;
  }

  await analyzeCurrentPolicy();
}

function downloadFile(filename, content, mimeType) {
  const blob = new Blob([content], { type: mimeType });
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  document.body.appendChild(link);
  link.click();
  link.remove();
  URL.revokeObjectURL(url);
}

function exportMarkdown() {
  if (!currentOutput) return;
  const lines = [
    "# T&C Buster — Plain-Language Policy Summary",
    "",
    `**Summary:** ${currentOutput.summary || ""}`,
    "",
    "## Key Obligations",
    ...(currentOutput.key_obligations || []).map((item) => `- ${item}`),
    "",
    "## Flagged Conditions & Human Verification",
    ...(currentOutput.risk_flags || []).map((flag) => {
      const checked = verifiedSet.has(flag.id) ? "x" : " ";
      return [
        `### [${checked}] ${flag.id}: ${flag.title} (${flag.severity} · ${flag.category})`,
        `- **Why it matters:** ${flag.why_it_matters}`,
        `- **Supporting quote (${flag.quote_match}):** "${flag.supporting_quote}"`,
        `- **Human check:** ${flag.human_check_prompt}`,
        ""
      ].join("\n");
    }),
    "## Questions to Consider",
    ...(currentOutput.questions_to_consider || []).map((q) => `- ${q}`),
    "",
    `> ${currentOutput.disclaimer}`
  ];
  downloadFile("tc-buster-report.md", lines.join("\n"), "text/markdown;charset=utf-8");
}

function populateSampleSelect() {
  sampleSelect.innerHTML = `<option value="">All ${Object.keys(sampleCatalog).length} Test Cases…</option>`;
  Object.values(sampleCatalog).forEach((s) => {
    const opt = document.createElement("option");
    opt.value = s.id;
    opt.textContent = `${s.id} [${s.type}] — ${s.title}`;
    sampleSelect.appendChild(opt);
  });
}

async function initializeApp() {
  promptPreview.textContent = PROMPT_DOCS.p1;
  populateSampleSelect();

  try {
    const healthResp = await fetch("/api/health");
    if (healthResp.ok) {
      const health = await healthResp.json();
      backendAvailable = true;
      if (health.default_provider === "gemini") {
        providerSelect.value = "gemini";
      }
      if (health.default_model) {
        modelInput.value = health.default_model;
      }
      backendStatusBadge.textContent = health.env_api_key_configured
        ? `${health.default_provider === "gemini" ? "Gemini" : "LLM"} Key Active`
        : "Backend Ready (Offline / Session Key)";
      backendStatusText.innerHTML = health.env_api_key_configured
        ? `<strong>Server Connected:</strong> Live <code>${escapeHtml(health.default_provider || "llm")}</code> key detected (<code>${escapeHtml(health.default_model || "")}</code>). 3-step <code>P1 → P2 → P3</code> chaining and multi-format uploads are enabled.`
        : "<strong>Server Connected:</strong> Multi-format upload (<code>.pdf</code>, <code>.docx</code>, <code>.html</code>, <code>.md</code>, <code>.txt</code>) ready. Pick Gemini / Groq / Ollama and paste a key, or use Offline Fallback.";
    }
  } catch {
    backendAvailable = false;
    backendStatusBadge.textContent = "Static Browser Mode";
  }

  if (backendAvailable) {
    try {
      const samplesResp = await fetch("/api/samples");
      if (samplesResp.ok) {
        const list = await samplesResp.json();
        const catalog = {};
        list.forEach((item) => {
          catalog[item.id] = item;
        });
        sampleCatalog = catalog;
        populateSampleSelect();
      }
    } catch {
      // Keep embedded fallback samples
    }
  }

  await loadSample("T01");
}

// Event Listeners
document.querySelectorAll(".sample-pills .pill-btn").forEach((btn) => {
  btn.addEventListener("click", () => loadSample(btn.getAttribute("data-sample")));
});

sampleSelect.addEventListener("change", (e) => {
  if (e.target.value) loadSample(e.target.value);
});

providerSelect.addEventListener("change", () => {
  const preset = PROVIDER_PRESETS[providerSelect.value] || PROVIDER_PRESETS.default;
  modelInput.value = preset.model;
  apiKeyInput.placeholder = preset.keyPlaceholder;
  if (providerSelect.value === "ollama" && !apiKeyInput.value.trim()) {
    apiKeyInput.value = "ollama";
  } else if (providerSelect.value !== "ollama" && apiKeyInput.value === "ollama") {
    apiKeyInput.value = "";
  }
});

document.querySelectorAll(".prompt-tabs .pill-btn").forEach((btn) => {
  btn.addEventListener("click", () => {
    const key = btn.getAttribute("data-prompt");
    document.querySelectorAll(".prompt-tabs .pill-btn").forEach((b) => {
      b.classList.toggle("is-active", b === btn);
    });
    promptPreview.textContent = PROMPT_DOCS[key];
  });
});

tabEdit.addEventListener("click", () => switchInputTab("edit"));
tabReader.addEventListener("click", () => switchInputTab("reader"));
tabCards.addEventListener("click", () => switchOutputTab("cards"));
tabJson.addEventListener("click", () => switchOutputTab("json"));
tabTrace.addEventListener("click", () => switchOutputTab("trace"));

policyInput.addEventListener("input", () => {
  updateCharCount();
  tabReader.textContent = "Highlight Reader";
});

fileInput.addEventListener("change", (e) => {
  const file = e.target.files?.[0];
  if (file) handleUploadedFile(file);
  e.target.value = "";
});

uploadZone.addEventListener("dragover", (e) => {
  e.preventDefault();
  uploadZone.classList.add("is-dragover");
});

uploadZone.addEventListener("dragleave", () => {
  uploadZone.classList.remove("is-dragover");
});

uploadZone.addEventListener("drop", (e) => {
  e.preventDefault();
  uploadZone.classList.remove("is-dragover");
  const file = e.dataTransfer?.files?.[0];
  if (file) handleUploadedFile(file);
});

document.getElementById("clear-btn").addEventListener("click", () => {
  showError("");
  policyInput.value = "";
  readerView.textContent = "";
  fileInput.value = "";
  uploadStatus.textContent = DEFAULT_UPLOAD_PROMPT;
  tabReader.textContent = "Highlight Reader";
  updateCharCount();
  switchInputTab("edit");
  modeIndicator.textContent = "Input cleared. Upload a file, paste policy text, or pick a sample.";
  renderOutput(
    {
      is_valid_policy: false,
      summary: "Paste policy text or upload a file on the left, then click 'Simplify & Flag Risks'.",
      key_obligations: [],
      risk_flags: [],
      questions_to_consider: []
    },
    ""
  );
});

analyzeBtn.addEventListener("click", analyzeCurrentPolicy);
document.getElementById("export-md-btn").addEventListener("click", exportMarkdown);
document.getElementById("export-json-btn").addEventListener("click", () => {
  if (!currentOutput) return;
  downloadFile(
    "tc-buster-output.json",
    JSON.stringify({ ...currentOutput, chain_trace: currentTrace }, null, 2),
    "application/json;charset=utf-8"
  );
});
document.getElementById("print-btn").addEventListener("click", () => window.print());

initializeApp();
