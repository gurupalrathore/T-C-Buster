# Prompt Evaluation Results — T&C Buster (C18)

- **Evaluation Mode:** `offline` (`deterministic-3stage-fallback`)
- **Total Test Cases:** `10`
- **Overall Pass Rate:** `10 / 10`
- **Validity Detection Accuracy:** `100%`
- **Average Exact Quote Match Ratio:** `100%`
- **Average Risk Category Recall:** `100%`

## Per-Case Benchmark Breakdown

| ID | Type | Title | Valid Match | Schema | Flags | Exact Quote Ratio | Category Recall | Result |
|---|---|---|---|---|---|---|---|---|
| T01 | Normal | Social Photo App Privacy & Terms | Yes | Yes | 5 | 1.00 | 1.00 | **PASS** |
| T02 | Normal | Cloud SaaS Subscription Terms | Yes | Yes | 4 | 1.00 | 1.00 | **PASS** |
| T03 | Edge | Minimal Ambiguous Clause (Edge Case) | Yes | Yes | 2 | 1.00 | 1.00 | **PASS** |
| T04 | Invalid | Non-Policy Input (Invalid Case) | Yes | Yes | 0 | 1.00 | 1.00 | **PASS** |
| T05 | Normal | E-Commerce Marketplace Terms | Yes | Yes | 3 | 1.00 | 1.00 | **PASS** |
| T06 | Normal | AI Workspace & Document Policy | Yes | Yes | 2 | 1.00 | 1.00 | **PASS** |
| T07 | Normal | Digital Wallet & Fintech Agreement | Yes | Yes | 3 | 1.00 | 1.00 | **PASS** |
| T08 | Normal | Fitness Wearable Biometric Policy | Yes | Yes | 3 | 1.00 | 1.00 | **PASS** |
| T09 | Edge | Contradictory & Truncated Excerpt (Edge Case) | Yes | Yes | 1 | 1.00 | 1.00 | **PASS** |
| T10 | Edge | Low-Risk Minimal Privacy Notice (Edge Case) | Yes | Yes | 0 | 1.00 | 1.00 | **PASS** |
