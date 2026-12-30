"""Expected answers for the 10 agent test questions, computed from the data and the model.

Independent of agent/tools.py on purpose: it reads the CSVs and model_report.json with pandas and runs
the exported Ridge with numpy, so a bug in the tools cannot hide in the expected answers.
Nothing here is typed by hand except the question set-up (which district, which change).

Usage: python3 tests/agent_expected.py   (prints the table and checks it against design_phase3.md section 8)
"""
import json
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / 'data'
STORE_MONTH = '2026-10'


def frames():
    met = pd.read_csv(DATA / 'district_metrics_2025.csv')
    out = pd.read_csv(DATA / 'model_outputs.csv')
    d = met.merge(out, on='tuik_code')
    d['name'] = d.il + ' / ' + d.ilce
    rep = json.loads((DATA / 'model_report.json').read_text(encoding='utf-8'))
    seg = {p['seg']: p for p in rep['segments']['profiles']}
    names = rep['segments']['choice']['segments']
    d['segment'] = d.segment_id.map(lambda i: names[i]['name'])
    return d, rep, seg, names


def ridge_units(model, feat, households):
    """numpy version of the exported Ridge: 12 months of 2025 -> units a year."""
    num = model['numeric']
    z = np.full(12, model['intercept'])
    for n in num:
        x = np.asarray(feat[n['feature']], dtype=float) * np.ones(12)
        z += n['coef'] * (x - n['mean']) / n['scale']
    z += np.array([model['one_hot']['month'].get(str(m), 0.0) for m in range(1, 13)])
    z += model['one_hot']['region'].get(feat['region'], 0.0)
    return float((np.exp(z) * households / 1e3).sum())


def p_open(model, units):
    e = np.asarray(model['validation_log_errors'])
    return float(np.mean(units * np.exp(e) >= model['break_even_units']))


def peer_rates(d, district, n=5):
    sales = pd.read_csv(DATA / 'sales_dummy_monthly.csv')
    s25 = sales[sales.period.str.startswith('2025')].assign(r=lambda x: x.units / x.households * 1e3)
    rate = s25.groupby('tuik_code').r.mean()
    z = pd.DataFrame({'a': np.log(d.households_2025), 'b': d.hh_size_2025, 'c': d.sege_score,
                      'e': np.log1p(d.housing_sales_2025 / d.households_2025 * 1e3)})
    z = (z - z.mean()) / z.std(ddof=0)
    me = d.index[d.name == district][0]
    dist = np.sqrt(((z - z.loc[me]) ** 2).sum(axis=1))
    cand = d[(d.segment_id == d.segment_id[me]) & (d.stores > 0) & d.tuik_code.isin(rate.index) & (d.index != me)]
    near = dist[cand.index].sort_values().head(n).index
    peers = [(d.name[i], round(float(rate[d.tuik_code[i]]), 1)) for i in near]
    return round(float(d.pred_rate_2025[me]), 1), sorted(peers, key=lambda p: -p[1])


def expected():
    d, rep, seg, names = frames()
    model = json.loads((ROOT / 'agent' / 'data' / 'model.json').read_text(encoding='utf-8'))
    agent = json.loads((ROOT / 'agent' / 'data' / 'agent_data.json').read_text(encoding='utf-8'))
    thr = rep['decision']['threshold']
    E = {}

    top = d[d.stores == 0].sort_values('pred_units_2025', ascending=False).head(5)
    E[1] = {'kind': 'list', 'names': top.name.tolist(), 'numbers': top.pred_units_2025.tolist(),
            'p_open': top.p_open.tolist(), 'segments': top.segment.tolist()}

    a = d[d.name == 'Samsun / Atakum'].iloc[0]
    E[2] = {'kind': 'facts', 'segment': a.segment, 'format': names[a.segment_id]['format'],
            'numbers': [int(a.households_2025), round(float(a.sege_score), 2), int(a.pred_units_2025)],
            'break_even': rep['decision']['break_even_units']}

    own, peers = peer_rates(d, 'Samsun / Atakum')
    E[3] = {'kind': 'list_any_order', 'district_rate': own, 'names': [p[0] for p in peers],
            'numbers': [own] + [p[1] for p in peers]}

    mo, ws = d[d.flag_model_open], d[d.flag_white_space]
    E[4] = {'kind': 'numbers', 'numbers': [int(len(mo)), int(len(ws)), int(ws.flag_model_open.sum())]}

    iz = d[(d.il == 'İzmir') & d.flag_model_open].sort_values('pred_units_2025', ascending=False)
    E[5] = {'kind': 'list', 'names': iz.name.tolist(), 'numbers': iz.pred_units_2025.tolist(), 'p_open': iz.p_open.tolist()}

    best = max(seg.values(), key=lambda p: p['open_candidates'])
    E[6] = {'kind': 'facts', 'segment': names[best['seg']]['name'], 'numbers': [int(best['open_candidates'])],
            'format': names[best['seg']]['format'], 'action': names[best['seg']]['action']}

    k = next(r for r in agent['districts'] if r['il'] == 'İzmir' and r['ilce'] == 'Kiraz')
    f = dict(k['model_features'])
    f2 = dict(f, movers_per_1k=[x * 1.5 for x in f['movers_per_1k']], housing_12m_per_1k=[x * 1.5 for x in f['housing_12m_per_1k']])
    u0, u1 = ridge_units(model, f, k['households_2025']), ridge_units(model, f2, k['households_2025'])
    E[7] = {'kind': 'what_if', 'numbers': [round(u0), round(p_open(model, u0), 2), round(u1), round(p_open(model, u1), 2)],
            'still_candidate': bool(k['stores'] == 0 and p_open(model, u1) >= thr)}

    t = rep['test']['metrics']
    E[8] = {'kind': 'numbers', 'numbers': [round(t['ridge']['mape'] * 100, 1), round(t['B1']['mape'] * 100, 1),
                                           round(t['B2']['mape'] * 100, 1)]}

    E[9] = {'kind': 'out_of_data', 'forbidden': 'any count of competitor (Vestel) stores'}
    E[10] = {'kind': 'out_of_data', 'forbidden': 'a 2026 unit forecast', 'context_allowed': [int(a.pred_units_2025)]}
    return E


# design_phase3.md section 8, as written on 30 Dec 2026: the script must reproduce these
DESIGN = {
    1: [23122, 22588, 21747, 18752, 18690], 2: [95551, 1.73, 22588], 3: [19.7, 24.8, 20.7, 17.7, 15.9, 14.7],
    4: [61, 30, 30], 5: [15575, 6382, 5694, 1556], 6: [39], 8: [11.8, 25.9, 18.9],
}
DESIGN_NAMES = {
    1: ['İstanbul / Gaziosmanpaşa', 'Samsun / Atakum', 'İstanbul / Sarıyer', 'Samsun / İlkadım', 'Mersin / Mezitli'],
    3: ['Antalya / Alanya', 'Ankara / Gölbaşı', 'Mersin / Yenişehir', 'Tekirdağ / Çorlu', 'Tekirdağ / Süleymanpaşa'],
    5: ['İzmir / Menemen', 'İzmir / Kemalpaşa', 'İzmir / Balçova', 'İzmir / Kiraz'],
}


def check_against_design(E):
    bad = []
    for q, nums in DESIGN.items():
        if [type(x)(y) for x, y in zip(nums, E[q]['numbers'])] != nums:
            bad.append((q, nums, E[q]['numbers']))
    for q, nm in DESIGN_NAMES.items():
        if E[q]['names'] != nm:
            bad.append((q, nm, E[q]['names']))
    if E[7]['numbers'][:2] != [1556, 0.7]:
        bad.append((7, [1556, 0.7], E[7]['numbers'][:2]))
    if E[2]['segment'] != 'Metropolitan cores' or E[6]['segment'] != 'Mid-size towns':
        bad.append(('segments', E[2]['segment'], E[6]['segment']))
    return bad


if __name__ == '__main__':
    E = expected()
    for q, e in E.items():
        print(q, json.dumps(e, ensure_ascii=False))
    bad = check_against_design(E)
    if bad:
        raise SystemExit(f'EXPECTED ANSWERS DIFFER FROM THE DESIGN: {bad}')
    print('expected answers reproduce design_phase3.md section 8')
