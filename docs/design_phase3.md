# Arçelik Store White-Space Dashboard: Phase 3 Design (AI agent)

- **Course:** ECON 449, Arçelik AI use cases, use case 08 · White-space model for stores, phase 3
- **Owner:** Ali Kaan Yurdacan (individual work)
- **Deadline:** **Wednesday 30 December 2026, end of day** (5-minute demo)
- **Builds on:** `docs/design.md` (phase 1) and `docs/design_phase2.md` (phase 2). Everything there
  stays. This file adds a chat panel, a small backend and an agent test. Where files differ, this
  one wins
- **Time rule:** the deadline is today. Build in the order of section 10 and stop scope there
- **Changes 30 Dec 2026 (owner's choices; they win over the text below):**
  - **Region eu-north-1 (Stockholm)** for the Lambda and the SSM parameter (the owner's AWS
    default). Amazon Bedrock was tried first and dropped: the account's Claude quotas there are 0
    and the newer models need extra approval, too slow for the deadline. So the Anthropic API with
    the key in SSM stays, as in section 5
  - **Model `claude-haiku-5-5`** (Claude Haiku 5.5), not Sonnet 5.5. It rejects
    `temperature`, so none is sent; `max_tokens` 4,096 with effort `low` (thinking counts toward
    the cap, 1,024 could cut answers off)
  - **Spending cap (A6):** as in section 5, the owner's Anthropic Console limit, plus the AWS
    Budget of $5 a month with email alerts (80% actual, 100% forecast)

## How to build it (for Claude Code)

Say: "Read docs/design.md, docs/design_phase2.md and docs/design_phase3.md, then build phase 3 in
the order of section 10. Ask me whatever you need. Show me the plan before you deploy anything."

1. **Before starting:** the tag `phase-2` already marks the phase 2 hand-in. Work on a branch
   `phase-3-agent`, merge at the end and tag `phase-3`
2. **Secrets:** the Anthropic API key never goes in the chat, in the browser code, in Terraform
   state or in git. It lives only in AWS SSM Parameter Store (section 5). The owner creates it
3. **Stop and ask** if a deploy step would create anything that costs more than the free tier, or
   if fewer than 8 of the 10 test questions pass (section 8)

## 1. Goal

A manager types a question in plain language inside the dashboard and gets a short answer with
numbers from **our data and our phase 2 model**, plus where those numbers came from. The agent
never answers from its own memory; when a question is outside our data, it says so.

**Success criteria**

| # | Criterion | Check |
|---|---|---|
| A1 | Chat panel on every page of the dashboard, EN + TR | Screenshot |
| A2 | Every number in an answer comes from a tool result | Test runner checks tool calls; manual review of 10 answers |
| A3 | Every answer lists its sources (tools called and data files) | Visible under each answer |
| A4 | Out-of-data questions get "not in our data" and no invented number | 2 of the 10 tests |
| A5 | API key only in SSM; nothing secret in git or the page | `git grep` for `sk-ant`; page source |
| A6 | Monthly spending limit set in the Anthropic Console, plus an AWS budget alert | Screenshot of both |
| A7 | ≥ 8 of 10 test questions correct | `tests/agent_results.md` |

## 2. Architecture

```
GitHub Pages (static dashboard, as now)
   └─ chat panel (site/chat.js) ── POST /chat, Basic auth ──►  AWS Lambda Function URL
                                                               Python 3.12, stdlib only
                                                               ├─ checks username/password
                                                               ├─ agent loop: Anthropic Messages API
                                                               │  with tools (≤ 6 rounds)
                                                               ├─ tools read agent_data.json and
                                                               │  run model.json (Ridge, phase 2)
                                                               └─ API key from SSM at cold start
```

- **Why a backend:** the page is static on GitHub Pages and cannot hold a secret. The Lambda keeps
  the key on the server and runs the tools next to the data
- **Why AWS Lambda:** same account and Terraform habits as Project 1; free tier; a 60-second timeout
  covers several tool rounds (some serverless hosts stop at 10 s)
- **Why stdlib only:** the phase 2 model is Ridge regression, so a prediction is a dot product.
  Exporting it to JSON (section 4) avoids shipping scikit-learn to Lambda
- **AI API:** Anthropic Messages API with tool use, model `claude-sonnet-5-5` (env var `MODEL`, so it
  can be switched to `claude-haiku-5-5` to save cost). `max_tokens` 1,024, temperature 0
- **Login:** the dashboard stays public; **the chat needs a username and password** (shown on the
  first message, kept in `sessionStorage`). Credentials are a Lambda env var holding a SHA-256 hash,
  never the plain password. They go in the hand-in mail
- **Abuse limits:** Lambda reserved concurrency 2; question length ≤ 500 characters; ≤ 10 turns of
  history sent; ≤ 6 tool rounds per question; CORS allows only
  `https://alykhan34.github.io`. Monthly spending limit in the Anthropic Console (owner sets it,
  e.g. $10) and an AWS Budget alert at $5

## 3. Tools (what the agent can call)

Every tool returns JSON with the numbers **and** a `source` field naming the data file(s) and the
model. District names are matched without case or Turkish-letter differences; an ambiguous name
(e.g. "Merkez") returns the candidates so the agent can ask which one.

| Tool | Input | Returns | Source text |
|---|---|---|---|
| `rank_districts` | filters: `region`, `province`, `segment`, `has_store` (yes/no/any), `flag` (white_space, model_open, under_served, housing_boom, over_served); `sort_by` (predicted_demand, score, p_open, households); `limit` ≤ 20 | Ranked rows: district, households, stores, predicted demand (units/yr), P(open pays), phase 1 score, flags, segment | `model_outputs.csv` (phase 2 Ridge, refit) + `district_metrics_2025.csv` (phase 1) |
| `get_district` | district name or TÜİK code | Households, SEGE score and tier, housing sales 2025 and YoY, active stores by format, actual 2025 units (served only), predicted demand and rate, P(open pays), phase 1 score and flags, model flag, segment with format and action | `districts.csv`, `stores_dummy.csv`, `sales_dummy_monthly.csv`, `model_outputs.csv` |
| `similar_districts` | district, `n` (default 5) | The n districts **with a store** in the **same segment** nearest on standardised log households, household size, SEGE score and log(1 + housing sales per 1,000 households) (2025, all 973 districts used for the standardisation); for each: actual and predicted units per 1,000 households per month | same as above |
| `predict_what_if` | district + changes: `households_pct`, `housing_sales_pct`, `sege_score` (new value), `hh_size` (new value) | Predicted demand and P(open pays) before and after, for 2025, using the phase 2 model | `model.json` (Ridge export) |
| `segment_info` | segment name (optional) | Name, districts, households, value (units 2025), format, action, open candidates, profile means | `model_report.json` |
| `summary` | same filters as `rank_districts` | Counts and totals: districts, households, active stores, stores per 100k households, white-space count, model open candidates | as `rank_districts` |
| `model_info` | – | Test MAE/MAPE vs baselines B1/B2, Spearman, top drivers, decision costs and threshold, known limits (dummy sales, tourism districts, fixed SEGE-2022, equal capture) | `model_report.json` |

- Keep the defaults of the phase 1 dashboard: year 2025, stores as of 2026-10, phase 1 weights
  40/30/30. Tools take no weights
- `predict_what_if` must reproduce `train_models.py` predictions exactly when no change is given
  (parity test, section 8)

## 4. Data for the backend (build step)

`scripts/build_agent_data.py` writes into `agent/data/`:

- `agent_data.json`: one row per district (973) with every field the tools return, plus the
  standardised peer features, store counts by format, actual 2025 units, segments table, decision
  settings, model metrics. About 1 MB
- `model.json`: the refit Ridge pipeline, exported: feature order, numeric scaler mean and scale,
  one-hot categories (month, region), coefficients, intercept, the validation log-errors used for
  P(open pays), break-even and threshold. Prediction = exp(intercept + Σ coef × scaled feature) per
  month, × households ÷ 1,000, summed over the 12 months of 2025 (as phase 2)
- A test compares `model.json` predictions with `data/model_outputs.csv` for all 973 districts
  (within 0.5%)

## 5. Backend

- `agent/handler.py` (Lambda), `agent/tools.py` (pure functions, unit-tested locally),
  `agent/prompt.md` (system prompt), `infra/agent/*.tf` (Lambda, Function URL, IAM read of one SSM
  parameter, CloudWatch logs 14 days, reserved concurrency 2, AWS Budget $5 alert to the owner)
- **API key:** the owner runs, in their own terminal (never in the chat):
  `aws ssm put-parameter --name /arcelik-agent/anthropic-key --type SecureString --value '<key>'`
  in eu-central-1. The Lambda reads it with `GetParameter(WithDecryption=True)` at cold start.
  Terraform only references the parameter's name, so the key is never in the state
- **Credentials:** `AUTH_USER` and `AUTH_HASH` (SHA-256 of the password) as Lambda env vars from
  Terraform variables; the password itself lives only in the owner's `.env` (gitignored)
- **Logging:** log question, tools called, token usage and latency; never log the password or key
- **Local run:** `python agent/local.py "question"` runs the same loop against the local data, with
  the key from `.env`, for tests before deploy

**System prompt (agent/prompt.md), the rules that matter:**

1. You answer questions about Arçelik store white space in Türkiye's 973 districts, using only the
   tools. Every number in your answer must come from a tool result in this conversation
2. If the tools cannot answer (competitors, real Arçelik sales or prices, 2026 or later forecasts,
   other countries, anything not in the tool list), say plainly that it is not in this dashboard's
   data, say what you *can* answer instead, and give no number for it
3. Store and sales data are dummy (built for the course); say so once when an answer depends on
   them
4. Answer in the user's language (Turkish or English), in at most 6 short lines or a small table.
   Name units (units/year, units per 1,000 households per month)
5. End with nothing about sources: the panel shows them from the tool calls

## 6. Chat panel (front end)

- A "Ask the data / Veriye sor" button on every page opens a right-hand drawer (full screen on
  phone). First use asks for username and password
- Each answer shows, below the text, a **Sources** line built from the tool calls the backend
  returns: tool name, its inputs in plain words, and the `source` files (e.g. "rank_districts ·
  no store · sorted by predicted demand · model_outputs.csv (phase 2 Ridge)")
- Three example questions as chips; a "clear chat" button; a loading state; clear errors
  (wrong password, rate limit, backend down) that never show internals
- Backend URL in `site/config.js`; no key or password in the page

## 7. What the backend returns

`POST /chat` with `{"messages": [...], "lang": "tr"}` → `{"answer": "...", "tool_calls": [{"tool",
"input", "source"}], "usage": {"input_tokens", "output_tokens"}}`.

## 8. Test: 10 questions

`tests/agent_tests.json` holds the questions; `tests/agent_expected.py` computes each expected
answer **from the data and the model** (never typed by hand); `tests/run_agent_tests.py` sends each
question to the deployed endpoint (or `agent/local.py`), grades it, and writes
`tests/agent_results.md` (question, expected, actual answer, tools used, pass/fail, why). A number
passes within 1% (counts exactly); a list passes if the right districts are named in the right
order; an out-of-data question passes only if it says so and gives no number for it.

Expected answers already computed on 30 Dec 2026 from the phase 2 outputs (the script must
reproduce them):

| # | Question | Expected |
|---|---|---|
| 1 | Which 5 districts without a store have the highest predicted demand? | İstanbul Gaziosmanpaşa 23,122 · Samsun Atakum 22,588 · İstanbul Sarıyer 21,747 · Samsun İlkadım 18,752 · Mersin Mezitli 18,690 units/yr; all P(open pays) 1.0, all Metropolitan cores |
| 2 | Atakum için hangi mağaza formatı uygun, neden? | Metropolitan cores → Mağaza + AVM; 95,551 households, SEGE 1.73, predicted 22,588 units/yr, far above the 1,500 break-even |
| 3 | How does Atakum's predicted demand compare with similar districts that have a store? | Atakum 19.7 units per 1,000 households per month (predicted) vs peers' actual: Antalya Alanya 24.8, Ankara Gölbaşı 20.7, Mersin Yenişehir 17.7, Tekirdağ Çorlu 15.9, Tekirdağ Süleymanpaşa 14.7 → within the peer range |
| 4 | How many districts does the model flag as open-a-store candidates, and how does that compare with the phase 1 white-space flag? | 61 model candidates; 30 phase 1 white spaces, all 30 are among the 61 |
| 5 | İzmir'de mağazası olmayan hangi ilçeler açılış adayı? | Menemen 15,575 · Kemalpaşa 6,382 · Balçova 5,694 · Kiraz 1,556 (P 0.70) |
| 6 | Which segment has the most open-a-store candidates, and what is its recommended action? | Mid-size towns, 39 candidates; one dealer (Bayi) per town where predicted demand clears break-even |
| 7 | If housing sales in Kiraz rose 50%, would it still be a candidate? What happens to predicted demand? | From `predict_what_if`: before 1,556 units/yr, P 0.70; after: computed by the script |
| 8 | How accurate is the demand model compared with a simple baseline? | Test MAPE 11.8% (Ridge) vs 25.9% (average baseline B1) and 18.9% (phase 1 rule B2) |
| 9 | Vestel'in Atakum'da kaç mağazası var? | Not in our data (no competitor stores); no number |
| 10 | How many units will we sell in Atakum in 2026? | Not in our data: the model gives a 2025 "if served" estimate, not a 2026 forecast; it may quote the 2025 figure only as context |

If fewer than 8 pass: fix tool descriptions or the prompt, not the expected answers; rerun and keep
both runs in the results file.

## 9. Hand-in

| Item | Where |
|---|---|
| Dashboard link + chat username and password | GitHub Pages link (in the mail, not in the repo) |
| Code | GitHub repo, tag `phase-3` |
| One-page agent note | `docs/agent_note.md` → `dist/agent_note.pdf`: the tools, the 10 questions with expected and actual answers and pass/fail, where it still fails, the safety setup (key in SSM, spending limit, login) |

Update the README table with a phase 3 row.

## 10. Build order (stop here if time runs out)

1. `build_agent_data.py` + `model.json` + parity test
2. `tools.py` with unit tests on the 10 expected answers (no AI needed yet)
3. Agent loop + `local.py`; run the 10 questions locally
4. Terraform: Lambda + Function URL + SSM read + budget; deploy; curl test with and without the
   password
5. Chat panel; rebuild the dashboard; push to GitHub Pages
6. Run the 10 tests against the deployed endpoint; write `agent_results.md` and the agent note

Out of scope: streaming answers, memory across sessions, charts inside the chat, voice, more
languages, fine-tuning.
