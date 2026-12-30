"""Unit tests for agent/tools.py (no AI): the 10 expected answers, name matching, what-if parity.

Usage: python3 tests/test_agent_tools.py
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'agent'))
sys.path.insert(0, str(ROOT / 'tests'))
import tools as T  # noqa: E402
from agent_expected import expected  # noqa: E402

E = expected()
results = []


def check(name, cond, detail=''):
    results.append((name, bool(cond), detail))


def names(rows):
    return [r['district'] for r in rows]


# Q1 top 5 without a store by predicted demand
r = T.rank_districts(has_store='no', sort_by='predicted_demand', limit=5)
check('Q1 names and order', names(r['rows']) == E[1]['names'], names(r['rows']))
check('Q1 demand', [x['predicted_demand_units_per_year'] for x in r['rows']] == E[1]['numbers'])
check('Q1 P(open) and segment', [x['p_open_pays'] for x in r['rows']] == E[1]['p_open']
      and [x['segment'] for x in r['rows']] == E[1]['segments'])

# Q2 Atakum format
g = T.get_district('Atakum')
check('Q2 segment and format', g['segment']['name'] == E[2]['segment'] and g['segment']['format'] == E[2]['format'], g['segment'])
check('Q2 numbers', [g['households_2025'], round(g['sege_2022']['score'], 2), g['model']['predicted_demand_units_per_year']] == E[2]['numbers'])
check('Q2 break-even', g['model']['break_even_units_per_year'] == E[2]['break_even'])

# Q3 peers
s = T.similar_districts('Atakum', 5)
check('Q3 own predicted rate', s['district_predicted_rate_units_per_1k_hh_per_month'] == E[3]['district_rate'])
check('Q3 peers', sorted(names(s['peers'])) == sorted(E[3]['names']), names(s['peers']))
got = {p['district']: p['actual_rate_units_per_1k_hh_per_month'] for p in s['peers']}
check('Q3 peer actual rates', [got.get(n) for n in E[3]['names']] == E[3]['numbers'][1:], got)
check('Q3 within range', s['peer_actual_range'][0] <= s['district_predicted_rate_units_per_1k_hh_per_month'] <= s['peer_actual_range'][1])

# Q4 counts
m = T.summary()
check('Q4 model candidates / white space / overlap',
      [m['model_open_candidates'], m['white_space_districts'], m['white_space_also_model_open']] == E[4]['numbers'],
      [m['model_open_candidates'], m['white_space_districts'], m['white_space_also_model_open']])

# Q5 İzmir candidates without a store
r = T.rank_districts(province='izmir', has_store='no', flag='model_open', limit=20)
check('Q5 names and order', names(r['rows']) == E[5]['names'], names(r['rows']))
check('Q5 demand and P', [x['predicted_demand_units_per_year'] for x in r['rows']] == E[5]['numbers']
      and [x['p_open_pays'] for x in r['rows']] == E[5]['p_open'])

# Q6 segment with most candidates
si = T.segment_info()
best = max(si['segments'], key=lambda x: x['open_candidates'])
check('Q6 segment, count, action', [best['name'], best['open_candidates'], best['action']] ==
      [E[6]['segment'], E[6]['numbers'][0], E[6]['action']], best['name'])
check('Q6 segment_info by Turkish name', T.segment_info('orta buyuklukte ilceler')['segments'][0]['name'] == 'Mid-size towns')

# Q7 what-if
w = T.predict_what_if('Kiraz', housing_sales_pct=50)
check('Q7 before/after', [w['before']['predicted_demand_units_per_year'], w['before']['p_open_pays'],
                          w['after']['predicted_demand_units_per_year'], w['after']['p_open_pays']] == E[7]['numbers'], w)
check('Q7 still candidate', w['after']['model_open_candidate'] == E[7]['still_candidate'])

# Q8 accuracy
mi = T.model_info()
t = mi['test_metrics']
check('Q8 MAPE ridge / B1 / B2', [round(t['ridge']['mape'] * 100, 1), round(t['B1']['mape'] * 100, 1),
                                 round(t['B2']['mape'] * 100, 1)] == E[8]['numbers'])

# Q9 / Q10: nothing about competitors or 2026 in the tools' data
blob = json.dumps(T._load()[0], ensure_ascii=False).lower()
check('Q9 no competitor data', 'vestel' not in blob and 'competitor' not in json.dumps(T.TOOL_SPECS).lower()
      or 'no competitor' in json.dumps(mi).lower())
check('Q10 model_info says no 2026 forecast', any('2026' in x and 'no forecast' in x for x in mi['known_limits']))

# names: case, Turkish letters, province, code, ambiguity
check('name: lower-case ascii', T.get_district('sariyer')['district'] == 'İstanbul / Sarıyer')
check('name: upper-case Turkish', T.get_district('ATAKUM')['district'] == 'Samsun / Atakum')
check('name: province + district', T.get_district('İzmir Kiraz')['district'] == 'İzmir / Kiraz')
check('name: "Kiraz, İzmir"', T.get_district('Kiraz, İzmir')['district'] == 'İzmir / Kiraz')
check('name: TÜİK code', T.get_district(str(T.get_district('Atakum')['code']))['district'] == 'Samsun / Atakum')
amb = T.get_district('Merkez')
check('name: ambiguous returns candidates', amb.get('error') == 'ambiguous district name' and len(amb['candidates']) > 1, amb.get('error'))
check('name: unknown district', T.get_district('Atlantis')['error'] == 'district not found')

# what-if with no change reproduces the phase 2 prediction for every district (design section 3)
D, M = T._load()
worst = max(abs(T.predict_what_if(str(r['code']))['before']['predicted_demand_units_per_year'] - r['pred_units_2025'])
            for r in D['districts'])
check('what-if, no change = model_outputs.csv for all 973 (whole units)', worst <= 1, worst)
w0 = T.predict_what_if('Atakum')
check('what-if, no change: before == after', w0['before'] == w0['after'])

# limits, filters, sources
check('limit capped at 20', len(T.rank_districts(limit=500)['rows']) == 20)
check('region filter', all(x['region'].startswith('TR6') for x in T.rank_districts(region='Akdeniz')['rows']))
check('bad flag is an error, not an exception', 'error' in T.rank_districts(flag='nope'))
check('run_tool unknown and bad args', 'error' in T.run_tool('nope', {}) and 'error' in T.run_tool('get_district', {'x': 1}))
outs = [T.rank_districts(), T.get_district('Atakum'), T.similar_districts('Atakum'), T.predict_what_if('Atakum'),
        T.segment_info(), T.summary(), T.model_info(), T.get_district('Merkez')]
check('every tool returns a source', all(o.get('source') for o in outs))
check('every tool spec has a function', {s['name'] for s in T.TOOL_SPECS} == set(T.TOOLS))

# general review, 30 Dec 2026
both = T.rank_districts(flag=['white_space', 'housing_boom'], limit=20)
check('two flags must both hold (10 districts)', both['matching_districts'] == 10 and
      all({'white_space', 'housing_boom'} <= set(x['flags']) for x in both['rows']))
check('summary takes a flag list too', T.summary(flag=['white_space', 'housing_boom'])['districts'] == 10)
check('segment totals given (no own sums)', T.segment_info()['all_segments_total'] == {'districts': 973, 'open_candidates': 61})
rates = [x['predicted_rate_units_per_1k_hh_per_month'] for x in T.rank_districts(limit=20)['rows']]
check('rates rounded to 1 decimal', all(round(r, 1) == r for r in rates))

fails = [r for r in results if not r[1]]
for n, ok, det in results:
    print(('  ok   ' if ok else '  FAIL ') + n + ('' if ok else f'  -> {det}'))
print(f'\n{len(results) - len(fails)}/{len(results)} passed')
sys.exit(1 if fails else 0)
