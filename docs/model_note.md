# Arçelik white-space, phase 2: one-page model note

**ECON 449 · use case 08 · Ali Kaan Yurdacan · December 2026** · Dashboard: `whitespace_dashboard.html` (Model and Segments pages) · Code: `scripts/train_models.py`

**What we predict and why.** If Arçelik served a district, how many units a month would it sell there? Target: **units per 1,000 households per month** in district-months with at least one store (16,981 rows, 502 districts, 2023–2025). Applied to the 470 districts with no store, predicted rate × households over 2025 gives **predicted demand** (units a year). It replaces the hand-set phase 1 score as the ranking and feeds the open-a-store decision. **Sales are dummy** (`scripts/make_sales.py`, seed 2026) with known relationships built in, so the model can be checked against the truth.

**Features** (each known before the month it predicts): SEGE-2022 score, previous-year household size and log households, movers (homes sold in t−1 and t−2 per 1,000 households), housing sales of the last 12 months, calendar month, region. **Left out:** units and anything built from them, same-month housing sales, the phase 1 score, the store count, population growth.

**Split, fixed before any fit (seed 449).** Train: 402 districts, Jan 2023 – Jun 2025. Validation: the other 100 districts, Jan – Jun 2025 (model, settings and P(open) chosen here). **Test: the same 100 districts, Jul – Dec 2025, scored once** (30 Nov 2026, 13:13 UTC; later re-runs gave identical numbers). The chosen model was then refitted on all rows for the dashboard.

| Test set (99 unseen districts, Jul – Dec 2025) | MAE (units / 1k hh / month) | MAPE | Spearman, 6-month demand |
|---|---|---|---|
| B1 national average by month | 3.39 | 25.9% | 0.987 |
| B2 linear fit on the phase 1 score | 2.73 | 18.9% | 0.990 |
| **Ridge on log(rate) (chosen on validation)** | **1.60** | **11.8%** | **0.996** |
| Gradient boosting on log(rate) | 1.70 | 12.4% | 0.996 |
| Phase 1 score (ranking only) | – | – | 0.934 |

The model beats both baselines and the phase 1 ranking. 11.8% sits at the floor set by the built-in noise (~11.6%), which also explains why the simple Ridge edges out boosting: the dummy truth is mostly multiplicative, i.e. linear in log(rate). **Leakage check:** adding each district's average sales over all months (a target leak) cuts validation MAPE by 18%, so the check can catch a leak; the clean model is kept. (The design's first check, same-month housing sales, cannot drop here because the dummy sales use only t−1 and t−2.)

**Drivers** (permutation importance on test): movers 1.40, SEGE 1.16, month 0.43, household size 0.19, region 0.11. The model recovers the built-in relationships: +14% per SEGE point (truth +16%), summer and November peaks, hot regions up and cool regions down, +8% per household member (truth +10%). **Where it fails:** the 14 hidden second-home tourism districts in summer, average error −16% vs −2% elsewhere (3% of test rows, 13% of the 30 biggest under-predictions). That is a missing feature, not a bug.

**Decision.** One dealer breaks even at 1,500 units a year. A wrong "open" costs 3.0 M TL, a missed store 1.5 M TL, so **open if P(demand ≥ 1,500) ≥ 3.0 / (3.0 + 1.5) = 0.67**. P comes from the model's own errors on the 100 validation districts. Result: **61 🟢 open candidates**, 326k predicted units a year. They include all 30 phase 1 🔴 white-space districts plus 31 the hand-set score missed. The top five are Gaziosmanpaşa, Atakum, Sarıyer, İlkadım and Mezitli. The cost sliders on the Model page move the threshold.

**Segments** (k-means, 6 standardised features, all 973 districts; k = 5: silhouette 0.259, within 0.005 of k = 4, and it separates "watch" from "no store"):

| Segment | Districts | Households | Value 2025 (units) | 🟢 | Format · action |
|---|---|---|---|---|---|
| Metropolitan cores | 210 | 20.1 M | 3.82 M | 16 | Mağaza + AVM · fill the white spaces first |
| Mid-size towns | 345 | 5.1 M | 0.66 M | 39 | Bayi · a dealer where demand clears break-even |
| Young, large households | 115 | 1.6 M | 0.20 M | 6 | Bayi (value range) · instalments, value models |
| Small towns, housing rising | 110 | 0.44 M | 0.04 M | 0 | Small partner dealer · watch |
| Small, shrinking rural | 193 | 0.72 M | 0.07 M | 0 | No store · online + service network |

**Limits:** dummy sales (this shows the method, not Arçelik's market); equal capture share, so the store count does not change the rate and there is no cannibalisation; second-home tourism is invisible; SEGE-2022 is fixed for every year; the +2% a year trend is not modelled; validation covers Jan–Jun only (no July or November peak); P(open) rests on 100 district errors.
