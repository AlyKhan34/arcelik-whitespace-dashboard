"""Phase 3: data for the chat agent's backend (design_phase3.md section 4).

Writes agent/data/agent_data.json (one row per district plus tables the tools need) and
agent/data/model.json (the refit phase 2 Ridge, exported so a prediction is a dot product in plain
Python). Then checks that model.json reproduces data/model_outputs.csv for all 973 districts.

Usage: python3 scripts/build_agent_data.py
"""
import json
import math
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
import train_models as tm  # noqa: E402  (same features, pipeline and settings as phase 2)

ROOT = tm.ROOT
DATA = tm.DATA
OUT = ROOT / 'agent' / 'data'
STORE_MONTH = '2026-10'          # phase 1 default: stores active in October 2026
YEAR = 2025
FORMATS = ['Bayi', 'Mağaza', 'AVM']
PEER_FEATURES = ['log_households', 'hh_size', 'sege_score', 'log1p_housing_per_1k']
PARITY_TOL = 0.005               # model.json vs model_outputs.csv, relative, per district


def refit():
    """The phase 2 refit, exactly as train_models.run_all(): chosen model on all store-district months."""
    rep = json.loads((DATA / 'model_report.json').read_text(encoding='utf-8'))
    chosen = rep['chosen']
    if chosen['model'] != 'ridge':
        sys.exit(f'model.json export supports Ridge only; phase 2 chose {chosen["model"]}')
    split, _ = tm.make_split()
    f, d = tm.feature_frame()
    sales = pd.read_csv(DATA / 'sales_dummy_monthly.csv')
    sales['rate'] = sales.units / sales.households * 1e3
    p1 = pd.read_csv(DATA / 'district_metrics_2025.csv')[['tuik_code', 'score', 'stores']]
    s = tm.row_roles(sales, split).merge(f.drop(columns='households'), on=['tuik_code', 'period']).merge(p1, on='tuik_code')
    s['y'] = np.log(s.rate)
    final = tm.pipeline('ridge', chosen['params']).fit(s[tm.FEATURES], s.y)
    return final, f, d, sales, rep, len(s)


def export_model(final, rep, n_rows):
    pre, est = final.named_steps['pre'], final.named_steps['est']
    scaler = pre.named_transformers_['num']
    onehot = pre.named_transformers_['cat']
    names = list(pre.get_feature_names_out())
    n_num = len(tm.NUM)
    coef = [float(c) for c in est.coef_]
    cats = {col: [c.item() if hasattr(c, 'item') else c for c in cs] for col, cs in zip(tm.CAT, onehot.categories_)}
    one_hot_coef = {}
    k = n_num
    for col in tm.CAT:
        one_hot_coef[col] = {str(c): coef[k + i] for i, c in enumerate(cats[col])}
        k += len(cats[col])
    assert k == len(coef) == len(names)
    dec = rep['decision']
    return {
        'model': 'Ridge regression on log(units per 1,000 households per month), phase 2, refit on all store-district months',
        'alpha': rep['chosen']['params']['alpha'],
        'fit_rows': n_rows,
        'numeric': [{'feature': c, 'mean': float(m), 'scale': float(sc), 'coef': coef[i]}
                    for i, (c, m, sc) in enumerate(zip(tm.NUM, scaler.mean_, scaler.scale_))],
        'one_hot': one_hot_coef,             # unknown category -> 0 (handle_unknown='ignore')
        'intercept': float(est.intercept_),
        'prediction': 'rate_m = exp(intercept + sum(coef * (x - mean) / scale) + coef[month] + coef[region]); '
                      'units_year = sum over the 12 months of 2025 of rate_m * households_2025 / 1000',
        'validation_log_errors': dec['validation_log_errors'],
        'break_even_units': dec['break_even_units'],
        'threshold': dec['threshold'],
        'decision': {k: dec[k] for k in ('cost_false_yes_mtl', 'cost_false_no_mtl', 'fixed_cost_mtl', 'margin_tl_per_unit')},
        'p_open': 'mean over the validation log errors e of [units_year * exp(e) >= break_even_units]',
    }


def predict(model, row, households_2025):
    """Pure-Python prediction from model.json, the same function agent/tools.py uses (kept in step)."""
    num = {n['feature']: n for n in model['numeric']}
    units, rates = 0.0, []
    for m in range(12):
        z = model['intercept']
        for feat, n in num.items():
            x = row[feat][m] if isinstance(row[feat], list) else row[feat]
            z += n['coef'] * (x - n['mean']) / n['scale']
        z += model['one_hot']['month'].get(str(m + 1), 0.0)
        z += model['one_hot']['region'].get(row['region'], 0.0)
        r = math.exp(z)
        rates.append(r)
        units += r * households_2025 / 1e3
    return units, sum(rates) / 12


def build():
    final, f, d, sales, rep, n_rows = refit()
    model = export_model(final, rep, n_rows)
    met = pd.read_csv(DATA / 'district_metrics_2025.csv')
    out = pd.read_csv(DATA / 'model_outputs.csv')
    st = pd.read_csv(DATA / 'stores_dummy.csv', dtype={'open_month': str, 'close_month': str})
    act = st[(st.open_month <= STORE_MONTH) & (st.close_month.isna() | (st.close_month > STORE_MONTH))]
    by_fmt = act.groupby(['tuik_code', 'format']).size().unstack(fill_value=0).reindex(columns=FORMATS, fill_value=0)
    s25 = sales[sales.period.str.startswith(str(YEAR))]
    actual = s25.groupby('tuik_code').agg(units=('units', 'sum'), months=('units', 'size'),
                                          rate=('units', lambda u: 0.0))
    actual['rate'] = (s25.assign(r=s25.units / s25.households * 1e3).groupby('tuik_code').r.mean())
    f25 = f[f.year == YEAR].sort_values(['tuik_code', 'month'])
    feats = f25.groupby('tuik_code').agg(
        sege_score=('sege_score', 'first'), hh_size=('hh_size', 'first'), log_households=('log_households', 'first'),
        movers_per_1k=('movers_per_1k', list), housing_12m_per_1k=('housing_12m_per_1k', list),
        region=('region', 'first'))
    assert (f25.groupby('tuik_code').size() == 12).all()

    # peer features (2025, standardised over all 973 districts)
    pf = pd.DataFrame({'tuik_code': met.tuik_code,
                       'log_households': np.log(met.households_2025),
                       'hh_size': met.hh_size_2025,
                       'sege_score': met.sege_score,
                       'log1p_housing_per_1k': np.log1p(met.housing_sales_2025 / met.households_2025 * 1e3)}).set_index('tuik_code')
    pz = (pf - pf.mean()) / pf.std(ddof=0)

    seg = rep['segments']
    seg_names = tm.SEG_CHOICE['segments']
    rows = []
    o = out.set_index('tuik_code')
    for r in met.itertuples(index=False):
        c = r.tuik_code
        fr = feats.loc[c]
        n_fmt = by_fmt.loc[c].to_dict() if c in by_fmt.index else {k: 0 for k in FORMATS}
        a = actual.loc[c] if c in actual.index else None
        rows.append({
            'code': int(c), 'il': r.il, 'ilce': r.ilce, 'region': r.region,
            'households_2025': int(r.households_2025), 'households_2024': int(r.households_2024),
            'population_2025': int(r.population_2025), 'hh_size_2025': float(r.hh_size_2025),
            'sege_score': float(r.sege_score), 'sege_tier': int(r.sege_kademe), 'sege_rank': int(r.sege_rank),
            'housing_sales_2024': int(r.housing_sales_2024), 'housing_sales_2025': int(r.housing_sales_2025),
            'housing_yoy_pct': None if pd.isna(r.housing_yoy_pct) else float(r.housing_yoy_pct),
            'housing_per_1k_hh': float(r.housing_per_1k_hh), 'housing_data': r.housing_data,
            'stores': int(r.stores), 'stores_by_format': {k: int(v) for k, v in n_fmt.items()},
            'stores_per_100k_hh': float(r.stores_per_100k_hh),
            'actual_units_2025': None if a is None else int(a.units),
            'actual_months_2025': None if a is None else int(a.months),
            'actual_rate_2025': None if a is None else round(float(a.rate), 3),
            'pred_units_2025': int(o.loc[c, 'pred_units_2025']), 'pred_rate_2025': float(o.loc[c, 'pred_rate_2025']),
            'p_open': float(o.loc[c, 'p_open']), 'flag_model_open': bool(o.loc[c, 'flag_model_open']),
            'segment_id': int(o.loc[c, 'segment_id']),
            'score': float(r.score), 'rank': int(r.rank),
            'flags': [k for k in ('white_space', 'under_served', 'housing_boom', 'over_served') if getattr(r, f'flag_{k}')],
            'peer_z': [round(float(pz.loc[c, k]), 6) for k in PEER_FEATURES],
            'model_features': {'sege_score': float(fr.sege_score), 'hh_size': float(fr.hh_size),
                               'log_households': float(fr.log_households),
                               'movers_per_1k': [float(x) for x in fr.movers_per_1k],
                               'housing_12m_per_1k': [float(x) for x in fr.housing_12m_per_1k],
                               'region': fr.region},
        })

    hh_all = sum(x['households_2025'] for x in rows)
    st_all = sum(x['stores'] for x in rows)
    data = {
        'about': {
            'year': YEAR, 'stores_as_of': STORE_MONTH, 'phase1_weights': {'households': 40, 'income': 30, 'housing': 30},
            'districts': len(rows), 'national_stores_per_100k_hh': round(st_all / hh_all * 1e5, 2),
            'dummy_note': 'Store and sales data are dummy (built for the course); households, housing sales and SEGE are real public data.',
            'units': {'pred_units_2025': 'units a year if served (2025)', 'rate': 'units per 1,000 households per month'},
        },
        'peer_features': PEER_FEATURES,
        'segments': [{
            'id': p['seg'], 'name': seg_names[p['seg']]['name'], 'name_tr': seg_names[p['seg']]['name_tr'],
            'format': seg_names[p['seg']]['format'], 'format_tr': seg_names[p['seg']]['format_tr'],
            'action': seg_names[p['seg']]['action'], 'action_tr': seg_names[p['seg']]['action_tr'],
            'districts': int(p['districts']), 'households': int(p['households']),
            'value_units_2025': int(round(p['value_units_2025'])), 'open_candidates': int(p['open_candidates']),
            'profile_means': {k: round(float(p[k]), 3) for k in ('median_households', 'hh_size', 'sege_score',
                                                                   'housing_per_1k', 'housing_growth', 'pop_growth_pct')},
        } for p in seg['profiles']],
        'segment_choice': {'k': seg['k'], 'features': seg['features'], 'reason': seg['choice']['reason_en']},
        'model_metrics': {
            'test': rep['test']['metrics'], 'test_first_scored_at': rep['test']['first_scored_at'],
            'validation': rep['validation'], 'chosen': rep['chosen']['model'], 'alpha': rep['chosen']['params']['alpha'],
            'importance': [{'feature': i['feature'], 'mae_increase': round(i['mae_increase'], 3)} for i in rep['importance']],
            'split': rep['split'], 'leakage_check_passed': rep['leakage_check']['passed'],
            'tourism_check': rep['tourism_check'],
        },
        'decision': {k: model[k] for k in ('break_even_units', 'threshold')} | model['decision'],
        'districts': rows,
    }
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / 'model.json').write_text(json.dumps(model, ensure_ascii=False, indent=1), encoding='utf-8')
    (OUT / 'agent_data.json').write_text(json.dumps(data, ensure_ascii=False, separators=(',', ':')), encoding='utf-8')
    return data, model


def parity(data, model):
    worst, bad = 0.0, []
    errs, be = model['validation_log_errors'], model['break_even_units']
    for r in data['districts']:
        u, rate = predict(model, r['model_features'], r['households_2025'])
        # the CSV holds whole units, so allow its rounding (0.5 unit) on top of the relative tolerance
        rel = max(abs(u - r['pred_units_2025']) - 0.5, 0) / max(r['pred_units_2025'], 1)
        p = sum(u * math.exp(e) >= be for e in errs) / len(errs)
        worst = max(worst, rel)
        if rel > PARITY_TOL or abs(p - r['p_open']) > 0.0105 or abs(rate - r['pred_rate_2025']) > 0.001 + 1e-3 * rate:
            bad.append((r['il'], r['ilce'], r['pred_units_2025'], round(u, 1), r['p_open'], p))
    print(f'parity: {len(data["districts"])} districts, worst relative difference {worst:.2e} (tolerance {PARITY_TOL})')
    if bad:
        sys.exit(f'PARITY FAILED for {len(bad)} districts, e.g. {bad[:3]}')
    print('PARITY OK: model.json reproduces model_outputs.csv (units, rate and P(open pays))')


if __name__ == '__main__':
    data, model = build()
    for p in (OUT / 'agent_data.json', OUT / 'model.json'):
        print(f'wrote {p.relative_to(ROOT)} ({p.stat().st_size / 1e6:.2f} MB)')
    parity(data, model)
