"""Tools the chat agent can call (design_phase3.md section 3). Pure functions, stdlib only.

Every tool returns a JSON-able dict with the numbers and a `source` field naming the data files and
the model. Data: agent/data/agent_data.json and agent/data/model.json (scripts/build_agent_data.py).
"""
import json
import math
import re
import unicodedata
from pathlib import Path

HERE = Path(__file__).resolve().parent
DATA_DIR = HERE / 'data'
FLAGS = ['white_space', 'model_open', 'under_served', 'housing_boom', 'over_served']
SORTS = {'predicted_demand': 'pred_units_2025', 'score': 'score', 'p_open': 'p_open', 'households': 'households_2025'}
MAX_LIMIT = 20

SRC_RANK = 'model_outputs.csv (phase 2 Ridge, refit) + district_metrics_2025.csv (phase 1 score and flags)'
SRC_DISTRICT = 'districts.csv, stores_dummy.csv (stores as of 2026-10), sales_dummy_monthly.csv (2025), model_outputs.csv (phase 2 Ridge)'
SRC_MODEL = 'model.json (phase 2 Ridge export)'
SRC_REPORT = 'model_report.json (phase 2)'

_D = None
_M = None


def _load():
    global _D, _M
    if _D is None:
        _D = json.loads((DATA_DIR / 'agent_data.json').read_text(encoding='utf-8'))
        _M = json.loads((DATA_DIR / 'model.json').read_text(encoding='utf-8'))
        for r in _D['districts']:
            r['_key'] = norm(r['ilce'])
            r['_full'] = norm(r['il'] + ' ' + r['ilce'])
            r['_il'] = norm(r['il'])
    return _D, _M


# ------------------------------------------------------------------------------------------------ names
_TR = str.maketrans({'ı': 'i', 'İ': 'i', 'I': 'i', 'ş': 's', 'Ş': 's', 'ğ': 'g', 'Ğ': 'g', 'ü': 'u', 'Ü': 'u',
                     'ö': 'o', 'Ö': 'o', 'ç': 'c', 'Ç': 'c', 'â': 'a', 'î': 'i', 'û': 'u'})


def norm(s):
    """Case- and Turkish-letter-insensitive key: 'İstanbul / Sarıyer' -> 'istanbul sariyer'."""
    s = str(s).translate(_TR).lower()
    s = unicodedata.normalize('NFKD', s)
    s = ''.join(ch for ch in s if not unicodedata.combining(ch))
    return ' '.join(re.sub(r'[^a-z0-9]+', ' ', s).split())


def find_district(name):
    """Return (row, None) or (None, error dict with candidates)."""
    D, _ = _load()
    q = str(name).strip()
    if q.isdigit():
        hit = [r for r in D['districts'] if r['code'] == int(q)]
        if hit:
            return hit[0], None
    k = norm(q)
    for key in ('_full', '_key'):
        hit = [r for r in D['districts'] if r[key] == k]
        if len(hit) == 1:
            return hit[0], None
        if len(hit) > 1:
            return None, {'error': 'ambiguous district name', 'query': q,
                          'candidates': [f"{r['il']} / {r['ilce']}" for r in hit],
                          'hint': 'call again with the province, e.g. "Samsun Atakum"'}
    # province + district written in any order or with extra words ("Atakum, Samsun")
    words = set(k.split())
    hit = [r for r in D['districts'] if set(r['_key'].split()) <= words and set(r['_il'].split()) <= words]
    if len(hit) == 1:
        return hit[0], None
    hit = [r for r in D['districts'] if r['_key'].startswith(k) or k in r['_full']]
    if len(hit) == 1:
        return hit[0], None
    return None, {'error': 'district not found' if not hit else 'ambiguous district name', 'query': q,
                  'candidates': [f"{r['il']} / {r['ilce']}" for r in hit[:10]],
                  'hint': 'use a district (ilçe) name from Türkiye, optionally with its province'}


def _segment(sid):
    D, _ = _load()
    return next(s for s in D['segments'] if s['id'] == sid)


def _find_segment(q):
    D, _ = _load()
    if q is None or q == '':
        return None, None
    if isinstance(q, int) or str(q).isdigit():
        hit = [s for s in D['segments'] if s['id'] == int(q)]
    else:
        k = norm(q)
        hit = [s for s in D['segments'] if k in (norm(s['name']), norm(s['name_tr']))
               or k in norm(s['name']) or k in norm(s['name_tr'])]
    if len(hit) == 1:
        return hit[0], None
    return None, {'error': 'segment not found' if not hit else 'ambiguous segment', 'query': q,
                  'segments': [s['name'] for s in D['segments']]}


# ------------------------------------------------------------------------------------------------ rows
def _row_out(r, extra=()):
    seg = _segment(r['segment_id'])
    out = {'district': f"{r['il']} / {r['ilce']}", 'code': r['code'], 'region': r['region'],
           'households_2025': r['households_2025'], 'stores': r['stores'],
           'predicted_demand_units_per_year': r['pred_units_2025'],
           'predicted_rate_units_per_1k_hh_per_month': round(r['pred_rate_2025'], 1),
           'p_open_pays': r['p_open'], 'phase1_score': r['score'],
           'flags': r['flags'] + (['model_open'] if r['flag_model_open'] else []),
           'segment': seg['name']}
    for k in extra:
        out[k] = r[k]
    return out


def _filter(region=None, province=None, segment=None, has_store='any', flag=None):
    D, _ = _load()
    rows, notes = D['districts'], []
    if region:
        k = norm(region)
        hit = [r for r in rows if k in norm(r['region'])]
        if not hit:
            return None, {'error': 'region not found', 'query': region,
                          'regions': sorted({r['region'] for r in rows})}
        rows = hit
    if province:
        k = norm(province)
        hit = [r for r in rows if r['_il'] == k]
        if not hit:
            return None, {'error': 'province not found', 'query': province}
        rows = hit
    if segment not in (None, ''):
        seg, err = _find_segment(segment)
        if err:
            return None, err
        rows = [r for r in rows if r['segment_id'] == seg['id']]
    hs = (has_store or 'any').lower()
    if hs in ('yes', 'true'):
        rows = [r for r in rows if r['stores'] > 0]
    elif hs in ('no', 'false'):
        rows = [r for r in rows if r['stores'] == 0]
    elif hs != 'any':
        return None, {'error': 'has_store must be yes, no or any'}
    flags = flag if isinstance(flag, list) else ([flag] if flag else [])
    for f in flags:
        if f not in FLAGS:
            return None, {'error': f'unknown flag {f}', 'flags': FLAGS}
        rows = [r for r in rows if (r['flag_model_open'] if f == 'model_open' else f in r['flags'])]
    return rows, notes


def _filters_text(region, province, segment, has_store, flag):
    f = {'region': region, 'province': province, 'segment': segment,
         'has_store': None if (has_store or 'any') == 'any' else has_store, 'flag': flag}
    return {k: v for k, v in f.items() if v not in (None, '', [])}


# ------------------------------------------------------------------------------------------------ tools
def rank_districts(region=None, province=None, segment=None, has_store='any', flag=None,
                   sort_by='predicted_demand', limit=10):
    rows, err = _filter(region, province, segment, has_store, flag)
    if err:
        return err | {'source': SRC_RANK}
    if sort_by not in SORTS:
        return {'error': f'sort_by must be one of {list(SORTS)}', 'source': SRC_RANK}
    limit = max(1, min(int(limit or 10), MAX_LIMIT))
    key = SORTS[sort_by]
    rows = sorted(rows, key=lambda r: (-r[key], -r['pred_units_2025'], r['code']))
    return {'filters': _filters_text(region, province, segment, has_store, flag), 'sort_by': sort_by,
            'matching_districts': len(rows), 'rows': [_row_out(r) for r in rows[:limit]],
            'note': 'predicted demand = units a year if the district were served, phase 2 model, 2025',
            'source': SRC_RANK}


def get_district(district):
    r, err = find_district(district)
    if err:
        return err | {'source': SRC_DISTRICT}
    D, M = _load()
    seg = _segment(r['segment_id'])
    open_candidate = r['stores'] == 0 and r['p_open'] >= M['threshold']
    return {
        'district': f"{r['il']} / {r['ilce']}", 'code': r['code'], 'region': r['region'],
        'households_2025': r['households_2025'], 'population_2025': r['population_2025'],
        'household_size_2025': r['hh_size_2025'],
        'sege_2022': {'score': r['sege_score'], 'tier': r['sege_tier'], 'rank': r['sege_rank'], 'out_of': len(D['districts'])},
        'housing_sales': {'2024': r['housing_sales_2024'], '2025': r['housing_sales_2025'],
                          'yoy_pct': r['housing_yoy_pct'], 'per_1k_households_2025': r['housing_per_1k_hh']},
        'active_stores_2026_10': {'total': r['stores'], 'by_format': r['stores_by_format'],
                                  'per_100k_households': r['stores_per_100k_hh'],
                                  'national_per_100k_households': D['about']['national_stores_per_100k_hh']},
        'actual_2025': None if r['actual_units_2025'] is None else {
            'units': r['actual_units_2025'], 'months_with_a_store': r['actual_months_2025'],
            'rate_units_per_1k_hh_per_month': None if r['actual_rate_2025'] is None else round(r['actual_rate_2025'], 1)},
        'model': {'predicted_demand_units_per_year': r['pred_units_2025'],
                  'predicted_rate_units_per_1k_hh_per_month': round(r['pred_rate_2025'], 1),
                  'p_open_pays': r['p_open'], 'break_even_units_per_year': M['break_even_units'],
                  'threshold': round(M['threshold'], 3), 'model_open_candidate': open_candidate},
        'phase1': {'score': r['score'], 'rank': r['rank'], 'out_of': len(D['districts']), 'flags': r['flags']},
        'segment': {'name': seg['name'], 'name_tr': seg['name_tr'], 'format': seg['format'], 'format_tr': seg['format_tr'],
                    'action': seg['action'], 'action_tr': seg['action_tr']},
        'dummy_data': True,
        'source': SRC_DISTRICT,
    }


def similar_districts(district, n=5):
    r, err = find_district(district)
    if err:
        return err | {'source': SRC_DISTRICT}
    D, _ = _load()
    n = max(1, min(int(n or 5), 10))
    peers = [p for p in D['districts'] if p['segment_id'] == r['segment_id'] and p['stores'] > 0
             and p['actual_units_2025'] is not None and p['code'] != r['code']]
    peers.sort(key=lambda p: (math.dist(p['peer_z'], r['peer_z']), p['code']))
    seg = _segment(r['segment_id'])
    rows = [{'district': f"{p['il']} / {p['ilce']}", 'stores': p['stores'],
             'distance': round(math.dist(p['peer_z'], r['peer_z']), 3),
             'actual_rate_units_per_1k_hh_per_month': round(p['actual_rate_2025'], 1),
             'predicted_rate_units_per_1k_hh_per_month': round(p['pred_rate_2025'], 1)} for p in peers[:n]]
    rates = [x['actual_rate_units_per_1k_hh_per_month'] for x in rows]
    return {'district': f"{r['il']} / {r['ilce']}", 'stores': r['stores'], 'segment': seg['name'],
            'district_predicted_rate_units_per_1k_hh_per_month': round(r['pred_rate_2025'], 1),
            'district_actual_rate_units_per_1k_hh_per_month': None if r['actual_rate_2025'] is None else round(r['actual_rate_2025'], 1),
            'peers': rows, 'peer_actual_range': [min(rates), max(rates)] if rates else None,
            'method': 'same segment, has a store; nearest on standardised log households, household size, '
                      'SEGE score and log(1 + housing sales per 1,000 households), 2025',
            'source': SRC_DISTRICT}


def _predict(feat, households_2025):
    _, M = _load()
    num = {n['feature']: n for n in M['numeric']}
    units, rates = 0.0, []
    for m in range(12):
        z = M['intercept']
        for name, n in num.items():
            x = feat[name][m] if isinstance(feat[name], list) else feat[name]
            z += n['coef'] * (x - n['mean']) / n['scale']
        z += M['one_hot']['month'].get(str(m + 1), 0.0)
        z += M['one_hot']['region'].get(feat['region'], 0.0)
        rate = math.exp(z)
        rates.append(rate)
        units += rate * households_2025 / 1e3
    return units, sum(rates) / 12


def _p_open(units):
    _, M = _load()
    errs = M['validation_log_errors']
    return sum(units * math.exp(e) >= M['break_even_units'] for e in errs) / len(errs)


def predict_what_if(district, households_pct=None, housing_sales_pct=None, sege_score=None, hh_size=None):
    r, err = find_district(district)
    if err:
        return err | {'source': SRC_MODEL}
    _, M = _load()
    base = r['model_features']
    f = {k: (list(v) if isinstance(v, list) else v) for k, v in base.items()}
    hh = r['households_2025']
    changes = {}
    if households_pct not in (None, 0):
        g = 1 + float(households_pct) / 100
        if g <= 0:
            return {'error': 'households_pct must be above -100', 'source': SRC_MODEL}
        hh *= g
        f['log_households'] += math.log(g)
        f['movers_per_1k'] = [x / g for x in f['movers_per_1k']]          # same home sales, more households
        f['housing_12m_per_1k'] = [x / g for x in f['housing_12m_per_1k']]
        changes['households_pct'] = float(households_pct)
    if housing_sales_pct not in (None, 0):
        g = 1 + float(housing_sales_pct) / 100
        if g < 0:
            return {'error': 'housing_sales_pct must be -100 or above', 'source': SRC_MODEL}
        f['movers_per_1k'] = [x * g for x in f['movers_per_1k']]
        f['housing_12m_per_1k'] = [x * g for x in f['housing_12m_per_1k']]
        changes['housing_sales_pct'] = float(housing_sales_pct)
    if sege_score is not None:
        f['sege_score'] = float(sege_score)
        changes['sege_score'] = {'from': base['sege_score'], 'to': float(sege_score)}
    if hh_size is not None:
        f['hh_size'] = float(hh_size)
        changes['hh_size'] = {'from': base['hh_size'], 'to': float(hh_size)}
    u0, rate0 = _predict(base, r['households_2025'])
    u1, rate1 = _predict(f, hh)
    p0, p1 = _p_open(u0), _p_open(u1)
    thr = M['threshold']
    return {
        'district': f"{r['il']} / {r['ilce']}", 'stores': r['stores'], 'changes': changes,
        'before': {'predicted_demand_units_per_year': round(u0), 'rate_units_per_1k_hh_per_month': round(rate0, 2),
                   'p_open_pays': round(p0, 2), 'model_open_candidate': r['stores'] == 0 and p0 >= thr},
        'after': {'predicted_demand_units_per_year': round(u1), 'rate_units_per_1k_hh_per_month': round(rate1, 2),
                  'p_open_pays': round(p1, 2), 'model_open_candidate': r['stores'] == 0 and p1 >= thr},
        'change_pct': round((u1 / u0 - 1) * 100, 1),
        'threshold': round(thr, 3), 'break_even_units_per_year': M['break_even_units'],
        'how': 'phase 2 Ridge, 2025 months; housing_sales_pct scales home sales in t-1, t-2 and the last 12 months; '
               'households_pct scales households (home sales unchanged)',
        'source': SRC_MODEL,
    }


def segment_info(segment=None):
    D, _ = _load()
    if segment not in (None, ''):
        s, err = _find_segment(segment)
        if err:
            return err | {'source': SRC_REPORT}
        segs = [s]
    else:
        segs = D['segments']
    return {'segments': [{k: s[k] for k in ('name', 'name_tr', 'districts', 'households', 'value_units_2025',
                                            'open_candidates', 'format', 'format_tr', 'action', 'action_tr',
                                            'profile_means')} for s in segs],
            'k': D['segment_choice']['k'], 'clustering': 'k-means on ' + ', '.join(D['segment_choice']['features']),
            'all_segments_total': {'districts': sum(x['districts'] for x in D['segments']),
                                   'open_candidates': sum(x['open_candidates'] for x in D['segments'])},
            'value_note': 'value = actual 2025 units where the district has a store, predicted units elsewhere',
            'source': SRC_REPORT}


def summary(region=None, province=None, segment=None, has_store='any', flag=None):
    rows, err = _filter(region, province, segment, has_store, flag)
    if err:
        return err | {'source': SRC_RANK}
    D, _ = _load()
    hh = sum(r['households_2025'] for r in rows)
    st = sum(r['stores'] for r in rows)
    unserved = [r for r in rows if r['stores'] == 0]
    return {'filters': _filters_text(region, province, segment, has_store, flag),
            'districts': len(rows), 'households_2025': hh, 'active_stores_2026_10': st,
            'stores_per_100k_households': round(st / hh * 1e5, 2) if hh else None,
            'national_stores_per_100k_households': D['about']['national_stores_per_100k_hh'],
            'districts_without_store': len(unserved),
            'households_without_store': sum(r['households_2025'] for r in unserved),
            'predicted_demand_without_store_units_per_year': sum(r['pred_units_2025'] for r in unserved),
            'white_space_districts': sum('white_space' in r['flags'] for r in rows),
            'model_open_candidates': sum(r['flag_model_open'] for r in rows),
            'white_space_also_model_open': sum('white_space' in r['flags'] and r['flag_model_open'] for r in rows),
            'under_served': sum('under_served' in r['flags'] for r in rows),
            'housing_boom': sum('housing_boom' in r['flags'] for r in rows),
            'over_served': sum('over_served' in r['flags'] for r in rows),
            'source': SRC_RANK}


def model_info():
    D, M = _load()
    mm = D['model_metrics']
    t = mm['test']
    return {
        'target': 'units per 1,000 households per month, district-months with a store; Ridge on log(rate)',
        'chosen_model': mm['chosen'], 'alpha': mm['alpha'],
        'test_set': {'districts': 99, 'months': 'Jul-Dec 2025', 'scored_once_at': mm['test_first_scored_at'],
                     'rows': mm['split']['rows']['test']},
        'test_metrics': {k: {m: round(v, 3) for m, v in t[k].items()} for k in t},
        'metric_names': {'B1': 'national average rate by calendar month (baseline)',
                         'B2': 'linear fit of the rate on the phase 1 score (baseline)',
                         'ridge': 'chosen model', 'hgb': 'gradient boosting (not chosen)',
                         'phase1_score': 'phase 1 score, ranking only', 'mape': 'mean absolute % error',
                         'spearman': 'rank correlation of 6-month district demand'},
        'top_drivers_permutation_importance': mm['importance'][:5],
        'decision': {'break_even_units_per_year': M['break_even_units'], 'cost_wrong_open_mtl': M['decision']['cost_false_yes_mtl'],
                     'cost_missed_store_mtl': M['decision']['cost_false_no_mtl'], 'threshold': round(M['threshold'], 3),
                     'rule': 'open if P(demand >= break-even) >= threshold; P from the model errors on 100 validation districts'},
        'known_limits': ['store and sales data are dummy (built for the course)',
                         '2025 "if served" estimate only: no forecast for 2026 or later',
                         'second-home tourism districts are under-predicted in summer (about -16% vs -2% elsewhere)',
                         'SEGE-2022 is fixed for every year',
                         'equal capture share: store count does not change the rate, no cannibalisation',
                         'no competitor, price or real Arçelik sales data'],
        'source': SRC_REPORT + ', ' + SRC_MODEL,
    }


# ------------------------------------------------------------------------------------------------ API specs
_FILTER_PROPS = {
    'region': {'type': 'string', 'description': 'NUTS-1 region, e.g. "Akdeniz", "TR1 İstanbul", "Ege"'},
    'province': {'type': 'string', 'description': 'Province (il), e.g. "İzmir"'},
    'segment': {'type': 'string', 'description': 'Segment name, e.g. "Metropolitan cores", "Mid-size towns"'},
    'has_store': {'type': 'string', 'enum': ['yes', 'no', 'any'],
                  'description': 'yes = has an active Arçelik store (Oct 2026), no = no store'},
    'flag': {'anyOf': [{'type': 'string', 'enum': FLAGS},
                       {'type': 'array', 'items': {'type': 'string', 'enum': FLAGS}, 'minItems': 1}],
             'description': 'One flag, or a list of flags that must ALL hold (e.g. ["white_space", "housing_boom"]). '
                            'white_space (phase 1: score >= 70, no store), model_open (phase 2: no store and '
                            'P(open pays) >= 0.67), under_served, housing_boom, over_served. For "districts with '
                            'both X and Y" pass both here; never intersect two lists yourself'},
}

TOOL_SPECS = [
    {'name': 'rank_districts',
     'description': 'Ranked list of districts with households, stores, predicted demand (units/year if served, '
                    'phase 2 model), P(open pays), phase 1 score, flags and segment. Use for "which districts / '
                    'top N / best places" questions. Filters combine with AND.',
     'input_schema': {'type': 'object', 'properties': _FILTER_PROPS | {
         'sort_by': {'type': 'string', 'enum': list(SORTS), 'description': 'default predicted_demand'},
         'limit': {'type': 'integer', 'minimum': 1, 'maximum': MAX_LIMIT, 'description': 'default 10'}}}},
    {'name': 'get_district',
     'description': 'Everything about one district: households, SEGE, housing sales, active stores by format, '
                    'actual 2025 units (only if it has a store), predicted demand and rate, P(open pays), phase 1 '
                    'score and flags, model open candidate, segment with its recommended store format and action. '
                    'An ambiguous name returns candidates: ask the user which one.',
     'input_schema': {'type': 'object', 'properties': {
         'district': {'type': 'string', 'description': 'District (ilçe) name, optionally with province, or TÜİK code'}},
         'required': ['district']}},
    {'name': 'similar_districts',
     'description': 'The n districts WITH a store in the same segment that are most similar (households, household '
                    'size, SEGE, housing sales), with their actual and predicted units per 1,000 households per '
                    'month, to compare a district with served peers. In the answer, list EVERY peer by name with its '
                    'actual 2025 rate (a small table), next to the district\'s own predicted rate.',
     'input_schema': {'type': 'object', 'properties': {
         'district': {'type': 'string'}, 'n': {'type': 'integer', 'minimum': 1, 'maximum': 10, 'description': 'default 5'}},
         'required': ['district']}},
    {'name': 'predict_what_if',
     'description': 'Re-runs the phase 2 model for one district (2025) with changed inputs and returns predicted '
                    'demand and P(open pays) before and after, and whether it is an open-a-store candidate. '
                    'Percent changes are relative (50 = +50%).',
     'input_schema': {'type': 'object', 'properties': {
         'district': {'type': 'string'},
         'households_pct': {'type': 'number', 'description': '% change in households'},
         'housing_sales_pct': {'type': 'number', 'description': '% change in home sales'},
         'sege_score': {'type': 'number', 'description': 'new SEGE-2022 score (index, about -1.5 to 6)'},
         'hh_size': {'type': 'number', 'description': 'new average household size'}},
         'required': ['district']}},
    {'name': 'segment_info',
     'description': 'The k-means district segments: districts, households, value (units 2025), recommended store '
                    'format and action, open candidates, profile. Omit segment to get all five.',
     'input_schema': {'type': 'object', 'properties': {'segment': {'type': 'string'}}}},
    {'name': 'summary',
     'description': 'Counts and totals for a filtered set of districts (or all of Türkiye): districts, households, '
                    'active stores, stores per 100k households, districts without a store, white-space count, model '
                    'open candidates and how many white spaces are also model candidates, other flag counts.',
     'input_schema': {'type': 'object', 'properties': _FILTER_PROPS}},
    {'name': 'model_info',
     'description': 'How good the phase 2 demand model is: test MAE/MAPE vs baselines B1 and B2, Spearman, top '
                    'drivers, decision costs and threshold, and known limits.',
     'input_schema': {'type': 'object', 'properties': {}}},
]

TOOLS = {'rank_districts': rank_districts, 'get_district': get_district, 'similar_districts': similar_districts,
         'predict_what_if': predict_what_if, 'segment_info': segment_info, 'summary': summary, 'model_info': model_info}


def run_tool(name, args):
    """Run a tool by name with the model's input; never raise (errors go back to the model as data)."""
    fn = TOOLS.get(name)
    if fn is None:
        return {'error': f'unknown tool {name}', 'source': '-'}
    try:
        return fn(**(args or {}))
    except TypeError as e:
        return {'error': f'bad arguments: {e}', 'source': '-'}
    except (ValueError, KeyError) as e:
        return {'error': f'could not run {name}: {e}', 'source': '-'}
