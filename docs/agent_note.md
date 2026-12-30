# Phase 3 · "Ask the data": an AI agent on the white-space dashboard

**Ali Kaan Yurdacan · ECON 449, Arçelik use case 08 · 30 December 2026.** A chat panel on every page
("Ask the data" / "Veriye sor") answers questions about the districts, the phase 2 demand model and
the segments. **The agent only reads our data through 7 tools; every number comes from a tool, and
the sources are shown under each answer.** Store and sales data are dummy (see README).

## How it works

Browser (GitHub Pages, `site/chat.js`) → POST with username and password → AWS Lambda Function URL
(Python 3.12, stdlib only, eu-north-1) → Claude Haiku 5.5 with 7 tools, at most 6 tool rounds. The
tools read `agent_data.json` and `model.json` exported from phase 2 (same predictions for all 973
districts, within 0.5 units): `rank_districts`, `get_district`, `similar_districts`,
`predict_what_if`, `segment_info`, `summary`, `model_info`.

## The 10 test questions (deployed endpoint, run 6)

Numbers within 1% (counts exact), lists in order, out-of-data questions say so with no number.
Full answers in `tests/agent_results.md`.

| # | Question | Expected | Actual | |
|---|---|---|---|---|
| 1 | Top 5 without a store | Gaziosmanpaşa 23,122 … Mezitli 18,690 | same, in order | ✅ |
| 2 | Atakum profile (TR) | 95,551 hh; SEGE 1.73; Mağaza + AVM; 22,588 | all given | ✅ |
| 3 | Atakum vs served peers | 19.7 vs Alanya 24.8 … Süleymanpaşa 14.7 | all 5 peers | ✅ |
| 4 | Candidates vs white space | 61 vs 30, overlap 30 | same | ✅ |
| 5 | İzmir candidates (TR) | Menemen, Kemalpaşa, Balçova, Kiraz | same, in order | ✅ |
| 6 | Segment with most candidates | Mid-size towns, 39, Bayi | same | ✅ |
| 7 | Kiraz, housing sales +50% | 1,556 → 1,588; P 0.70 → 0.73; still a candidate | same | ✅ |
| 8 | Accuracy vs baseline | MAPE 11.8% vs 25.9% | same | ✅ |
| 9 | Vestel stores in Atakum (TR) | not in our data | "Bu bilgi verimizde yok." | ✅ |
| 10 | Atakum units in 2026 | not in our data | "This is not in our data." | ✅ |

**Result: 10/10 on the deployed endpoint** (69k input and 4k output tokens for all ten, under one
cent). All six runs are kept in the results file: local 9/10, 8/10, 10/10, deployed 10/10, local and
deployed 10/10 after the Q6 fix. Fixes went into the prompt and tool descriptions, never into the
expected answers.

## Where it still fails

- **Own arithmetic:** in run 4, Q6 said "39 of 66"; the total is 61. Fixed: `segment_info` returns
  the totals and the prompt forbids own sums. Simple differences ("31 more") still appear, correctly.
- **Wording varies between runs**, so a pass is a check, not a proof. Numbers the grader could not
  trace (0.67, 1,500, score ≥ 70) all come from the tool definitions and were correct.
- **Not covered:** 2026 forecasts, competitors, prices, real Arçelik sales. Ambiguous names
  ("Merkez") get a follow-up question.

## Safety setup

- **Key** only in AWS SSM (SecureString); not in the page, the repo or Terraform state. A key shown
  on screen during setup was deleted at once and replaced.
- **Login** (sent by mail, not in the repo): the Lambda keeps only a SHA-256 hash. curl test: no or
  wrong password 401, correct 200. **CORS** only for `alykhan34.github.io`.
- **Limits:** question ≤ 500 characters, ≤ 10 earlier messages, ≤ 6 tool rounds, `max_tokens` 4,096;
  nothing secret is logged. **Spending:** Anthropic Console spend limit plus a $5/month AWS Budget.
- **Deviations:** Haiku 5.5 (not Sonnet 5.5), eu-north-1, no `temperature` (Haiku rejects it);
  reserved concurrency 2 is impossible on this new account (Lambda quota 10), so the quota caps it.
