"""Generates DUMMY monthly Arçelik sales for every district-month with at least one active store.

The relationships below are built in on purpose (assignment rule 6), so a model has something
real to learn. They are documented in docs/design_phase2.md, section 2.

Usage: python make_sales.py DATA_DIR
Output: DATA_DIR/sales_dummy_monthly.csv  (tuik_code, period, active_stores, households, units)
"""
import sys
import numpy as np
import pandas as pd

D = sys.argv[1]
rng = np.random.default_rng(2026)

d = pd.read_csv(f'{D}/districts.csv')
hs = pd.read_csv(f'{D}/housing_sales_monthly.csv')
st = pd.read_csv(f'{D}/stores_dummy.csv', dtype={'close_month': str})

# ---- built-in relationships (the "truth" the model should find) ----
BASE = 8.0                       # units per 1,000 households per month in an average district
B_SEGE = 0.15                    # richer districts buy more:  x exp(0.15 * SEGE score)
B_HHSIZE = 0.10                  # bigger households buy slightly more: x exp(0.10 * (hh_size - 3.1))
MOVER_UNITS = 0.30               # each home sold in the previous 2 months adds 0.30 units (movers furnish)
SEASON = {1: .85, 2: .85, 3: .95, 4: 1.00, 5: 1.05, 6: 1.20, 7: 1.25, 8: 1.10,
          9: .95, 10: .95, 11: 1.25, 12: 1.05}   # summer = air conditioners, November = "Efsane Cuma"
REGION = {'TR6 Akdeniz': 1.12, 'TRC Güneydoğu Anadolu': 1.05,          # hot regions: more AC
          'TR9 Doğu Karadeniz': 0.90, 'TRA Kuzeydoğu Anadolu': 0.90}      # cool regions: less
TREND = 0.02                     # +2% a year in units
# Hidden on purpose (NOT given to the model): second-home tourism districts sell +35% in May-Sep.
# The model page should show these as its biggest misses.
TOURISM = {('Antalya', 'Alanya'), ('Antalya', 'Manavgat'), ('Antalya', 'Kemer'), ('Antalya', 'Kaş'),
           ('Muğla', 'Bodrum'), ('Muğla', 'Marmaris'), ('Muğla', 'Fethiye'), ('Muğla', 'Datça'),
           ('İzmir', 'Çeşme'), ('Aydın', 'Kuşadası'), ('Aydın', 'Didim'), ('Balıkesir', 'Ayvalık'),
           ('Balıkesir', 'Edremit'), ('Mersin', 'Erdemli')}
SIGMA_DISTRICT = 0.08            # unobserved district effect (local dealer quality etc.)
SIGMA_MONTH = 0.12               # month-to-month noise

months = pd.period_range('2023-01', '2025-12', freq='M')
d['district_effect'] = np.exp(rng.normal(0, SIGMA_DISTRICT, len(d)))
d['tourism'] = [(a, b) in TOURISM for a, b in zip(d.il, d.ilce)]
assert d.tourism.sum() == len(TOURISM), 'a tourism district name did not match'

hs['p'] = pd.PeriodIndex(hs.period, freq='M')
H = hs.pivot(index='tuik_code', columns='p', values='sales')
dec2022 = H[pd.Period('2023-01', 'M')]   # no Dec 2022 data: reuse Jan 2023 for the first lag

rows = []
for _, r in d.iterrows():
    s = st[st.tuik_code == r.tuik_code]
    for i, m in enumerate(months):
        ms = str(m)
        n = int(((s.open_month <= ms) & (s.close_month.isna() | (s.close_month > ms))).sum())
        if n == 0:
            continue
        hh = r[f'households_{m.year}']
        lag1 = H.at[r.tuik_code, months[i - 1]] if i >= 1 else dec2022[r.tuik_code]
        lag2 = H.at[r.tuik_code, months[i - 2]] if i >= 2 else dec2022[r.tuik_code]
        rate = (BASE * np.exp(B_SEGE * r.sege_score + B_HHSIZE * (r[f'hh_size_{m.year}'] - 3.1))
                * SEASON[m.month] * REGION.get(r.region, 1.0) * (1 + TREND) ** (i / 12)
                * (1.35 if r.tourism and m.month in (5, 6, 7, 8, 9) else 1.0))
        units = hh / 1000 * rate + MOVER_UNITS * (lag1 + lag2)
        units *= r.district_effect * np.exp(rng.normal(0, SIGMA_MONTH))
        rows.append((int(r.tuik_code), ms, n, int(hh), int(round(units))))

out = pd.DataFrame(rows, columns=['tuik_code', 'period', 'active_stores', 'households', 'units'])
out.to_csv(f'{D}/sales_dummy_monthly.csv', index=False)
print(out.shape, out.tuik_code.nunique(), 'districts;', 'units/1k hh/month median',
      round((out.units / out.households * 1000).median(), 1), '; total 2025 units',
      out[out.period.str.startswith('2025')].units.sum())
