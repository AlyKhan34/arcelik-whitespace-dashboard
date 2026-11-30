"""Phase 2 models (docs/design_phase2.md): split, features, baselines, models, leakage check, single
test scoring, refit, decision probabilities and k-means segments. Re-runnable and seeded.

Usage:
  python3 scripts/train_models.py split       # fix the split once and print its summary (fits nothing)
  python3 scripts/train_models.py segments    # k-means diagnostics only (elbow, silhouette, profiles)
  python3 scripts/train_models.py all         # everything; writes model_outputs.csv, model_monthly_2025.csv,
                                              # model_report.json

Order inside `all` (the test set cannot influence any choice):
  1. features for every district-month          4. leakage check, on validation
  2. baselines B1, B2 fitted on train           5. test set scored ONCE (timestamp in the report)
  3. Ridge and gradient boosting: settings and  6. drivers + misses (after the test scoring)
     model chosen on validation MAE             7. refit on all store-district months, predict 2025,
                                                   P(open pays), segments
"""
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.cluster import KMeans
from sklearn.compose import ColumnTransformer
from sklearn.ensemble import HistGradientBoostingRegressor
from sklearn.inspection import permutation_importance
from sklearn.linear_model import LinearRegression, Ridge
from sklearn.metrics import silhouette_score
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import OneHotEncoder, StandardScaler

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / 'data'
SPLIT_SEED = 449
TRAIN_SHARE = 0.80
TRAIN_END = '2025-06'                    # train: train districts, Jan 2023 - Jun 2025
VAL = ('2025-01', '2025-06')             # validation: held-out districts, Jan - Jun 2025
TEST = ('2025-07', '2025-12')            # test: held-out districts, Jul - Dec 2025 (scored once)

NUM = ['sege_score', 'hh_size', 'log_households', 'movers_per_1k', 'housing_12m_per_1k']
CAT = ['month', 'region']
FEATURES = NUM + CAT
LEAK = 'same_month_housing_per_1k'       # leakage check only: known only after the month (design's check)
TARGET_LEAK = 'log_district_mean_rate'   # leakage check only: built from the outcome itself

RIDGE_ALPHAS = [0.01, 0.1, 1, 10, 100]
HGB_GRID = [dict(learning_rate=lr, max_leaf_nodes=leaves, max_iter=it, l2_regularization=l2)
            for lr in (0.05, 0.1) for leaves in (15, 31) for it in (200, 500) for l2 in (0.0, 1.0)]

DECISION = {'break_even_units': 1500, 'cost_false_yes_mtl': 3.0, 'cost_false_no_mtl': 1.5,
            'fixed_cost_mtl': 4.2, 'margin_tl_per_unit': 2800}
LEAK_MIN_DROP = 0.10                     # the leaky model must cut validation MAPE by >= 10% (relative)

# Segments (section 4). K and the names are set after reading the elbow / silhouette charts and the
# profiles (`segments` stage); clusters are numbered by size of their mean log households, largest first.
SEG_FEATURES = ['log_households', 'hh_size', 'sege_score', 'log_housing_per_1k', 'housing_growth', 'pop_growth']
SEG_K = 5
SEG_CHOICE = {
    'reason_en': 'k = 5. Silhouette is highest at k = 2 (0.301), but that only splits big from small districts. '
                 'Within the useful range 4-6, k = 5 (0.259) is within 0.005 of k = 4 (0.264) and separates small towns '
                 'where housing is picking up (watch) from shrinking rural districts (no store): two different actions. '
                 'k = 6 only splits the metropolitan cores into two groups that get the same format, and silhouette drops to 0.239.',
    'reason_tr': 'k = 5. Silhouette en yüksek k = 2\'de (0,301) ama bu yalnızca büyük ve küçük ilçeleri ayırır. Kullanışlı 4-6 '
                 'aralığında k = 5 (0,259), k = 4\'ün (0,264) yalnızca 0,005 altında ve konutu canlanan küçük ilçeleri (izle) '
                 'nüfusu azalan kırsal ilçelerden (mağaza yok) ayırıyor: iki farklı aksiyon. k = 6 yalnızca büyükşehir '
                 'merkezlerini aynı formatı alan iki gruba böler ve silhouette 0,239\'a düşer.',
    'segments': [
        {'name': 'Metropolitan cores', 'name_tr': 'Büyükşehir merkezleri', 'format': 'Mağaza + AVM', 'format_tr': 'Mağaza + AVM',
         'action': 'Fill the white spaces first: these districts hold most of the value.',
         'action_tr': 'Önce buradaki boşlukları doldurun: değerin büyük kısmı bu ilçelerde.'},
        {'name': 'Mid-size towns', 'name_tr': 'Orta büyüklükte ilçeler', 'format': 'Bayi', 'format_tr': 'Bayi',
         'action': 'One dealer per town where predicted demand clears break-even.',
         'action_tr': 'Tahmini talebin başabaş noktasını geçtiği her ilçeye bir bayi.'},
        {'name': 'Young, large households', 'name_tr': 'Genç, kalabalık haneler', 'format': 'Bayi (value range)', 'format_tr': 'Bayi (ekonomik seri)',
         'action': 'Dealers with instalment credit and value models.',
         'action_tr': 'Taksitli satış ve ekonomik modellerle çalışan bayiler.'},
        {'name': 'Small towns, housing picking up', 'name_tr': 'Konutu canlanan küçük ilçeler', 'format': 'Small partner dealer', 'format_tr': 'Küçük iş ortağı bayi',
         'action': 'Watch: open when predicted demand clears break-even.',
         'action_tr': 'İzleyin: tahmini talep başabaşı geçince açın.'},
        {'name': 'Small, shrinking rural', 'name_tr': 'Küçülen kırsal ilçeler', 'format': 'No store', 'format_tr': 'Mağaza yok',
         'action': 'Serve through online sales and the service network.',
         'action_tr': 'Online satış ve servis ağı ile hizmet verin.'},
    ]}

# The hidden tourism list lives in the generator. It is read ONLY to evaluate the R7 check (misses),
# never as a feature.
TOURISM = {('Antalya', 'Alanya'), ('Antalya', 'Manavgat'), ('Antalya', 'Kemer'), ('Antalya', 'Kaş'),
           ('Muğla', 'Bodrum'), ('Muğla', 'Marmaris'), ('Muğla', 'Fethiye'), ('Muğla', 'Datça'),
           ('İzmir', 'Çeşme'), ('Aydın', 'Kuşadası'), ('Aydın', 'Didim'), ('Balıkesir', 'Ayvalık'),
           ('Balıkesir', 'Edremit'), ('Mersin', 'Erdemli')}


# ============================================================================== split
def make_split():
    """80% / 20% of the store districts, random with seed 449, chosen once and saved."""
    path = DATA / 'split.csv'
    sales = pd.read_csv(DATA / 'sales_dummy_monthly.csv')
    codes = np.sort(sales.tuik_code.unique())
    if path.exists():                    # never redraw: the split is fixed at the start
        split = pd.read_csv(path)
        assert sorted(split.tuik_code) == list(codes), 'split.csv does not match the sales districts'
        return split, False
    order = np.random.default_rng(SPLIT_SEED).permutation(len(codes))
    n_train = int(round(TRAIN_SHARE * len(codes)))
    sets = np.where(np.isin(np.arange(len(codes)), order[:n_train]), 'train', 'holdout')
    split = pd.DataFrame({'tuik_code': codes, 'set': sets})
    split.to_csv(path, index=False)
    return split, True


def row_roles(s, split):
    """Which set each district-month belongs to (train / validation / test / unused)."""
    s = s.merge(split, on='tuik_code', how='left')
    role = np.full(len(s), 'unused', dtype=object)
    role[(s.set == 'train') & (s.period <= TRAIN_END)] = 'train'
    role[(s.set == 'holdout') & s.period.between(*VAL)] = 'validation'
    role[(s.set == 'holdout') & s.period.between(*TEST)] = 'test'
    s['role'] = role
    return s


def split_summary(split, created):
    sales = pd.read_csv(DATA / 'sales_dummy_monthly.csv')
    d = pd.read_csv(DATA / 'districts.csv')
    s = row_roles(sales, split)
    print(f"split.csv {'written now' if created else 'already fixed, reused'}: "
          f"{(split.set == 'train').sum()} train districts, {(split.set == 'holdout').sum()} held-out districts")
    print(s.groupby('role').agg(rows=('units', 'size'), districts=('tuik_code', 'nunique'),
                                first=('period', 'min'), last=('period', 'max')).to_string())
    g = split.merge(d, on='tuik_code')
    print(g.groupby('set').agg(districts=('tuik_code', 'size'), median_households_2025=('households_2025', 'median'),
                               mean_sege=('sege_score', 'mean')).round(2).to_string())


# ============================================================================== features
def feature_frame():
    """Features for every district x month (Jan 2023 - Dec 2025), each known before the month."""
    d = pd.read_csv(DATA / 'districts.csv')
    hs = pd.read_csv(DATA / 'housing_sales_monthly.csv')
    months = sorted(hs.period.unique())
    H = hs.pivot(index='tuik_code', columns='period', values='sales').reindex(columns=months)
    Hv = H.to_numpy(dtype=float)                       # districts x 36
    # no Dec 2022 in the data: Jan 2023 stands in for it (design section 3, same rule as the generator)
    ext = np.concatenate([Hv[:, :1], Hv], axis=1)      # column 0 = stand-in Dec 2022, column j+1 = month j
    rows = []
    di = d.set_index('tuik_code')
    for j, per in enumerate(months):
        y, mo = int(per[:4]), int(per[5:])
        py = max(2023, y - 1)                          # previous year (2023 value for 2023 months)
        hh_prev = di[f'households_{py}'].reindex(H.index).to_numpy(float)
        lag1, lag2 = ext[:, j], ext[:, max(j - 1, 0)]  # t-1, t-2 (Jan 2023: stand-in twice, Feb: Jan + stand-in)
        lo = max(0, j + 1 - 12)
        avail = ext[:, lo:j + 1]                       # t-1 ... t-12 that exist (incl. the Dec 2022 stand-in)
        h12 = avail.mean(axis=1) * 12                  # yearly equivalent of the available months
        rows.append(pd.DataFrame({
            'tuik_code': H.index, 'period': per, 'year': y, 'month': mo,
            'hh_size': di[f'hh_size_{py}'].reindex(H.index).to_numpy(float),
            'log_households': np.log(hh_prev),
            'movers_per_1k': (lag1 + lag2) / hh_prev * 1e3,
            'housing_12m_per_1k': h12 / hh_prev * 1e3,
            LEAK: Hv[:, j] / hh_prev * 1e3,
            'households': di[f'households_{y}'].reindex(H.index).to_numpy(float)}))
    f = pd.concat(rows, ignore_index=True)
    f = f.merge(d[['tuik_code', 'il', 'ilce', 'region', 'sege_score']], on='tuik_code')
    return f, d


def pipeline(kind, params, cols=NUM):
    num = ('num', StandardScaler(), cols) if kind == 'ridge' else ('num', 'passthrough', cols)
    pre = ColumnTransformer([num, ('cat', OneHotEncoder(handle_unknown='ignore', sparse_output=False), CAT)])
    if kind == 'ridge':
        est = Ridge(alpha=params['alpha'])
    else:
        est = HistGradientBoostingRegressor(random_state=0, early_stopping=False, **params)
    return Pipeline([('pre', pre), ('est', est)])


def metrics(pred, actual):
    return {'mae': float(np.mean(np.abs(pred - actual))), 'mape': float(np.mean(np.abs(pred - actual) / actual))}


def spearman(a, b):
    return float(pd.Series(a).rank().corr(pd.Series(b).rank()))


# ============================================================================== segments
def segment_frame(d):
    hs25 = d.housing_sales_2025 / d.households_2025 * 1e3
    return pd.DataFrame({
        'tuik_code': d.tuik_code,
        'log_households': np.log(d.households_2025),
        'hh_size': d.hh_size_2025,
        'sege_score': d.sege_score,
        'log_housing_per_1k': np.log1p(hs25),
        'housing_growth': np.log((d.housing_sales_2025 + 5) / (d.housing_sales_2023 + 5)),
        'pop_growth': d.population_2025 / d.population_2023 - 1})


def kmeans_all(d):
    X = segment_frame(d)
    Z = StandardScaler().fit_transform(X[SEG_FEATURES])
    diag, fits = [], {}
    for k in range(2, 11):
        km = KMeans(n_clusters=k, n_init=20, random_state=0).fit(Z)
        diag.append({'k': k, 'inertia': float(km.inertia_), 'silhouette': float(silhouette_score(Z, km.labels_))})
        # stable ids: order clusters by mean log households, largest first
        order = X.groupby(km.labels_).log_households.mean().sort_values(ascending=False).index
        relabel = {old: new for new, old in enumerate(order)}
        fits[k] = np.array([relabel[l] for l in km.labels_])
    return X, diag, fits


def profiles(d, X, labels):
    g = X.assign(seg=labels, households=d.households_2025.values, population_growth_pct=X.pop_growth * 100,
                 housing_per_1k=d.housing_sales_2025.values / d.households_2025.values * 1e3)
    return g.groupby('seg').agg(districts=('tuik_code', 'size'), households=('households', 'sum'),
                                median_households=('households', 'median'), hh_size=('hh_size', 'mean'),
                                sege_score=('sege_score', 'mean'), housing_per_1k=('housing_per_1k', 'mean'),
                                housing_growth=('housing_growth', 'mean'), pop_growth_pct=('population_growth_pct', 'mean'))


def segments_stage():
    d = pd.read_csv(DATA / 'districts.csv')
    X, diag, fits = kmeans_all(d)
    print(pd.DataFrame(diag).round(3).to_string(index=False))
    for k in (4, 5, 6):
        print(f'\n--- k = {k}')
        print(profiles(d, X, fits[k]).round(2).to_string())


# ============================================================================== built-in relationships
def relationships(rid, importance, tourism_check, test_mape):
    """Did the model find the relationships built into the dummy data (design_phase2.md section 2)?
    Evidence comes from the Ridge coefficients (log scale) and the permutation importance on test."""
    pre, est = rid.named_steps['pre'], rid.named_steps['est']
    names = [n.split('__', 1)[1] for n in pre.get_feature_names_out()]
    coef = dict(zip(names, est.coef_))
    scale = dict(zip(NUM, pre.named_transformers_['num'].scale_))
    per_unit = lambda f: float(np.exp(coef[f] / scale[f]) - 1)          # % change in rate per unit of f
    rank = {x['feature']: k + 1 for k, x in enumerate(importance)}
    months = {m: coef[f'month_{m}'] for m in range(1, 13)}
    mm = np.mean(list(months.values())); mult = {m: float(np.exp(v - mm)) for m, v in months.items()}
    regs = {n[len('region_'):]: v for n, v in coef.items() if n.startswith('region_')}
    rm = np.mean(list(regs.values())); rmult = {r: float(np.exp(v - rm)) for r, v in regs.items()}
    hot = ['TR6 Akdeniz', 'TRC Güneydoğu Anadolu']; cool = ['TR9 Doğu Karadeniz', 'TRA Kuzeydoğu Anadolu']
    sege, hh = per_unit('sege_score'), per_unit('hh_size')
    floor = 0.116
    return [
        {'id': 'R1', 'status': 'found' if sege > 0 and rank['sege_score'] <= 3 else 'partly',
         'evidence': {'driver_rank': rank['sege_score'], 'pct_per_sege_point': sege, 'truth_pct': float(np.exp(0.15) - 1)}},
        {'id': 'R2', 'status': 'found' if rank['movers_per_1k'] <= 2 else 'partly',
         'evidence': {'driver_rank': rank['movers_per_1k'], 'pct_per_mover_per_1k': per_unit('movers_per_1k')}},
        {'id': 'R3', 'status': 'found' if rank['month'] <= 4 and min(mult[6], mult[7], mult[11]) > max(mult[1], mult[2]) else 'partly',
         'evidence': {'driver_rank': rank['month'], 'month_multiplier': mult}},
        {'id': 'R4', 'status': 'found' if all(rmult[r] > 1 for r in hot) and all(rmult[r] < 1 for r in cool) else 'partly',
         'evidence': {'driver_rank': rank['region'], 'region_multiplier': {r: rmult[r] for r in hot + cool}}},
        {'id': 'R5', 'status': 'found' if hh > 0 else 'partly',
         'evidence': {'driver_rank': rank['hh_size'], 'pct_per_person': hh, 'truth_pct': float(np.exp(0.10) - 1)}},
        {'id': 'R6', 'status': 'not_modelled', 'evidence': {'note': 'no time-trend feature; +2% a year is small next to the noise'}},
        {'id': 'R7', 'status': 'missed_as_expected' if tourism_check['over_represented'] else 'partly', 'evidence': tourism_check},
        {'id': 'R8', 'status': 'found' if test_mape < floor * 1.1 else 'partly',
         'evidence': {'test_mape': test_mape, 'noise_floor_mape': floor}},
    ]


# ============================================================================== everything
def run_all():
    t0 = datetime.now(timezone.utc)
    split, _ = make_split()
    f, d = feature_frame()
    sales = pd.read_csv(DATA / 'sales_dummy_monthly.csv')
    sales['rate'] = sales.units / sales.households * 1e3
    p1 = pd.read_csv(DATA / 'district_metrics_2025.csv')[['tuik_code', 'score', 'stores']]
    s = row_roles(sales, split).merge(f.drop(columns='households'), on=['tuik_code', 'period']).merge(p1, on='tuik_code')
    s['tourism'] = [(a, b) in TOURISM for a, b in zip(s.il, s.ilce)]
    s['y'] = np.log(s.rate)
    tr, va = s[s.role == 'train'], s[s.role == 'validation']
    print(f'rows: train {len(tr)}, validation {len(va)}, test {int((s.role == "test").sum())}')

    # ---------------- baselines (fitted on train)
    b1_month = tr.groupby('month').rate.mean()
    b1 = lambda df: df.month.map(b1_month).to_numpy()
    b2_fit = LinearRegression().fit(tr[['score']], tr.rate)
    b2 = lambda df: b2_fit.predict(df[['score']])

    # ---------------- model settings and family chosen on validation MAE (rate scale)
    grid = []
    for kind, params_list in (('ridge', [{'alpha': a} for a in RIDGE_ALPHAS]), ('hgb', HGB_GRID)):
        for params in params_list:
            m = pipeline(kind, params).fit(tr[FEATURES], tr.y)
            grid.append({'model': kind, 'params': params, **metrics(np.exp(m.predict(va[FEATURES])), va.rate.to_numpy())})
    best = {k: min((g for g in grid if g['model'] == k), key=lambda g: g['mae']) for k in ('ridge', 'hgb')}
    chosen = min(best.values(), key=lambda g: g['mae'])
    print('validation MAE  B1 %.3f  B2 %.3f  ridge %.3f  hgb %.3f  -> chosen %s %s' % (
        metrics(b1(va), va.rate.to_numpy())['mae'], metrics(b2(va), va.rate.to_numpy())['mae'],
        best['ridge']['mae'], best['hgb']['mae'], chosen['model'], chosen['params']))
    fitted = {k: pipeline(k, best[k]['params']).fit(tr[FEATURES], tr.y) for k in best}
    model = fitted[chosen['model']]
    val_pred = {'B1': b1(va), 'B2': b2(va), 'ridge': np.exp(fitted['ridge'].predict(va[FEATURES])),
                'hgb': np.exp(fitted['hgb'].predict(va[FEATURES]))}
    validation = {k: metrics(v, va.rate.to_numpy()) for k, v in val_pred.items()}

    # ---------------- leakage check (validation only; owner's choice 30 Nov 2026)
    # The check that counts adds a TARGET leak: each district's mean sales rate over all its months,
    # including the month being predicted. Validation error must drop >= 10%; then the clean model is kept.
    # The design's original check (same-month housing sales) is reported too: it cannot drop here,
    # because the dummy sales depend only on housing sales in t-1 and t-2.
    s[TARGET_LEAK] = np.log(s.groupby('tuik_code').rate.transform('mean'))
    tr, va = s[s.role == 'train'], s[s.role == 'validation']

    def leak_try(col):
        cols = NUM + [col]
        m = pipeline(chosen['model'], chosen['params'], cols).fit(tr[cols + CAT], tr.y)
        r = metrics(np.exp(m.predict(va[cols + CAT])), va.rate.to_numpy())
        return r, float(1 - r['mape'] / validation[chosen['model']]['mape'])
    tl, tl_drop = leak_try(TARGET_LEAK)
    sm, sm_drop = leak_try(LEAK)
    leak = {'set': 'validation', 'clean': validation[chosen['model']], 'required_drop': LEAK_MIN_DROP,
            'feature': TARGET_LEAK, 'leaky': tl, 'relative_mape_drop': tl_drop, 'passed': bool(tl_drop >= LEAK_MIN_DROP),
            'design_check': {'feature': LEAK, 'leaky': sm, 'relative_mape_drop': sm_drop,
                             'corr_with_movers': float(np.corrcoef(f.movers_per_1k, f[LEAK])[0, 1]),
                             'note': 'no drop: the dummy sales use housing sales of t-1 and t-2 only, so month t adds nothing'}}
    print('leakage check (validation): clean MAPE %.3f | target leak %.3f (drop %.0f%%) -> %s | same-month housing %.3f (drop %.1f%%)' % (
        leak['clean']['mape'], tl['mape'], tl_drop * 100, 'works' if leak['passed'] else 'DID NOT DROP', sm['mape'], sm_drop * 100))
    if not leak['passed']:
        sys.exit('STOP: the leakage check did not catch the target leak. Investigate before going on.')

    # ---------------- the test set, scored once
    te = s[s.role == 'test'].copy()
    test_scored_at = datetime.now(timezone.utc).isoformat(timespec='seconds')
    te_pred = {'B1': b1(te), 'B2': b2(te), 'ridge': np.exp(fitted['ridge'].predict(te[FEATURES])),
               'hgb': np.exp(fitted['hgb'].predict(te[FEATURES]))}
    test = {k: metrics(v, te.rate.to_numpy()) for k, v in te_pred.items()}
    te['pred_rate'] = te_pred[chosen['model']]
    te['pred_units'] = te.pred_rate * te.households / 1e3
    agg = te.groupby('tuik_code').agg(actual=('units', 'sum'), score=('score', 'first'),
                                      **{f'pred_{k}': ('households', 'size') for k in te_pred})
    for k, v in te_pred.items():
        agg[f'pred_{k}'] = (te.assign(u=v * te.households / 1e3).groupby('tuik_code').u.sum())
    spear = {k: spearman(agg[f'pred_{k}'], agg.actual) for k in te_pred}
    spear['phase1_score'] = spearman(agg.score, agg.actual)
    for k in test: test[k]['spearman'] = spear[k]
    test['phase1_score'] = {'spearman': spear['phase1_score']}
    # keep the first scoring moment across re-runs (the run is deterministic, so the numbers must match)
    rp = DATA / 'model_report.json'
    first_at, runs = test_scored_at, 1
    if rp.exists():
        old = json.loads(rp.read_text())
        if old.get('test', {}).get('chosen_model') == chosen['model']:
            prev = old['test']['metrics'][chosen['model']]['mape']
            assert abs(prev - test[chosen['model']]['mape']) < 1e-9, 'test result changed between runs: investigate'
            first_at, runs = old['test']['first_scored_at'], old['test'].get('runs', 1) + 1
    print('TEST (this run %s; first scored %s; run %d)' % (test_scored_at, first_at, runs))
    for k, v in test.items(): print('  %-12s %s' % (k, {a: round(b, 3) for a, b in v.items()}))

    # ---------------- drivers (test set, after the scoring)
    def mae_scorer(est, X, y): return -np.mean(np.abs(np.exp(est.predict(X)) - np.exp(y)))
    pi = permutation_importance(model, te[FEATURES], te.y, scoring=mae_scorer, n_repeats=10, random_state=0)
    importance = sorted(({'feature': c, 'mae_increase': float(m), 'sd': float(sd)}
                         for c, m, sd in zip(FEATURES, pi.importances_mean, pi.importances_std)), key=lambda x: -x['mae_increase'])
    rid = fitted['ridge']
    names = list(rid.named_steps['pre'].get_feature_names_out())
    coefs = [{'term': n.replace('num__', '').replace('cat__', ''), 'coef': float(c)} for n, c in zip(names, rid.named_steps['est'].coef_)]

    # ---------------- where it gets things wrong (test)
    te['pct_error'] = te.pred_rate / te.rate - 1
    te['summer'] = te.month.isin([5, 6, 7, 8, 9])
    miss_cols = ['tuik_code', 'il', 'ilce', 'region', 'period', 'units', 'pred_units', 'pct_error', 'tourism']
    misses = te.reindex(te.pct_error.abs().sort_values(ascending=False).index).head(15)[miss_cols]
    under = te.sort_values('pct_error').head(30)
    tour_rows = te.tourism & te.summer
    tourism_check = {'test_rows': int(len(te)), 'tourism_summer_rows': int(tour_rows.sum()),
                     'share_of_test_rows': float(tour_rows.mean()),
                     'share_of_30_biggest_under_predictions': float((under.tourism & under.summer).mean()),
                     'mean_pct_error_tourism_summer': float(te.loc[tour_rows, 'pct_error'].mean()),
                     'mean_pct_error_other': float(te.loc[~tour_rows, 'pct_error'].mean())}
    tourism_check['over_represented'] = tourism_check['share_of_30_biggest_under_predictions'] > 2 * tourism_check['share_of_test_rows']
    by_region = te.groupby('region').apply(lambda g: pd.Series(metrics(g.pred_rate, g.rate) | {'rows': len(g)}), include_groups=False)

    # ---------------- refit on all store-district months, predict 2025 for every district
    allrows = s
    final = pipeline(chosen['model'], chosen['params']).fit(allrows[FEATURES], allrows.y)
    f25 = f[f.year == 2025].copy()
    f25['pred_rate'] = np.exp(final.predict(f25[FEATURES]))
    f25['pred_units'] = f25.pred_rate * f25.households / 1e3
    out = f25.groupby('tuik_code').agg(pred_rate_2025=('pred_rate', 'mean'), pred_units_2025=('pred_units', 'sum')).reset_index()

    # ---------------- P(open pays): district-level validation errors of the train-fitted model
    vd = va.assign(pred=val_pred[chosen['model']] * va.households / 1e3).groupby('tuik_code').agg(actual=('units', 'sum'), pred=('pred', 'sum'))
    errs = np.log(vd.actual / vd.pred).to_numpy()
    be = DECISION['break_even_units']
    out['p_open'] = [float(np.mean(u * np.exp(errs) >= be)) for u in out.pred_units_2025]
    threshold = DECISION['cost_false_yes_mtl'] / (DECISION['cost_false_yes_mtl'] + DECISION['cost_false_no_mtl'])
    out = out.merge(p1[['tuik_code', 'stores']], on='tuik_code')
    out['flag_model_open'] = (out.stores == 0) & (out.p_open >= threshold)

    # ---------------- segments
    X, diag, fits = kmeans_all(d)
    seg_report = {'features': SEG_FEATURES, 'diagnostics': diag, 'k': SEG_K, 'choice': SEG_CHOICE}
    if SEG_K:
        labels = fits[SEG_K]
        out = out.merge(pd.DataFrame({'tuik_code': X.tuik_code, 'segment_id': labels}), on='tuik_code')
        out['segment_name'] = out.segment_id.map(lambda i: SEG_CHOICE['segments'][i]['name'])
        prof = profiles(d, X, labels)
        actual25 = sales[sales.period.str.startswith('2025')].groupby('tuik_code').units.sum()
        val = out.set_index('tuik_code').pred_units_2025.copy()
        val.loc[actual25.index] = actual25            # actual units where the district sold in 2025
        prof['value_units_2025'] = pd.Series(val.values, index=out.set_index('tuik_code').segment_id.reindex(val.index).values).groupby(level=0).sum()
        prof['open_candidates'] = out.groupby('segment_id').flag_model_open.sum()
        seg_report['profiles'] = prof.reset_index().to_dict(orient='records')
        te_seg = te.merge(out[['tuik_code', 'segment_id']], on='tuik_code')
        seg_report['test_error'] = te_seg.groupby('segment_id').apply(lambda g: pd.Series(metrics(g.pred_rate, g.rate) | {'rows': len(g)}), include_groups=False).reset_index().to_dict(orient='records')

    # ---------------- monthly 2025 predictions (district page: actual vs predicted, refit model)
    monthly = f25[['tuik_code', 'period', 'pred_units']].round({'pred_units': 1})
    monthly.to_csv(DATA / 'model_monthly_2025.csv', index=False)
    out = out.drop(columns='stores')
    out['pred_rate_2025'] = out.pred_rate_2025.round(3); out['pred_units_2025'] = out.pred_units_2025.round(0).astype(int)
    out['p_open'] = out.p_open.round(3)
    out.to_csv(DATA / 'model_outputs.csv', index=False)

    report = {
        'generated_at': t0.isoformat(timespec='seconds'),
        'target': 'units per 1,000 households per month (district-months with >= 1 active store); models fit log(rate)',
        'features': FEATURES, 'feature_notes': {
            'hh_size, log_households': 'previous year (2023 value for 2023 months)',
            'movers_per_1k': 'housing sales t-1 and t-2 / previous-year households x 1,000; Jan 2023 stands in for Dec 2022',
            'housing_12m_per_1k': 'mean monthly housing sales over the available months t-1..t-12, x 12, / households x 1,000'},
        'dropped': ['units and anything derived from it', 'same-month housing sales', 'yearly totals for earlier months',
                    'phase 1 score', 'active_stores', 'population growth 2023-2025'],
        'split': {'seed': SPLIT_SEED, 'train_share': TRAIN_SHARE, 'train_months': ['2023-01', TRAIN_END], 'validation_months': list(VAL),
                  'test_months': list(TEST), 'districts': {k: int(v) for k, v in split.set.value_counts().items()},
                  'rows': {k: int(v) for k, v in s.role.value_counts().items()}},
        'validation_grid': grid, 'chosen': chosen, 'validation': validation, 'leakage_check': leak,
        'test': {'scored_at': test_scored_at, 'first_scored_at': first_at, 'runs': runs, 'chosen_model': chosen['model'],
                 'metrics': test, 'note': 'test scored once, after the model and its settings were chosen on validation'},
        'importance': importance, 'ridge_coefficients': coefs,
        'misses': misses.round(3).to_dict(orient='records'), 'tourism_check': tourism_check,
        'tourism_rows': te.loc[tour_rows].sort_values('pct_error')[miss_cols].round(3).to_dict(orient='records'),
        'error_by_region': by_region.reset_index().to_dict(orient='records'),
        'scatter_test': te.assign(tourism_summer=te.tourism & te.summer)[['tuik_code', 'period', 'rate', 'pred_rate', 'tourism_summer']].round(3).to_dict(orient='records'),
        'relationships': relationships(rid, importance, tourism_check, test[chosen['model']]['mape']),
        'decision': DECISION | {'threshold': threshold, 'validation_log_errors': sorted(map(float, errs)),
                                'open_candidates': int(out.flag_model_open.sum())},
        'refit': 'the chosen model is refitted on all store-district months; dashboard predictions use the refit',
        'segments': seg_report,
    }
    rp.write_text(json.dumps(report, ensure_ascii=False, indent=1, default=float))
    print(f'open candidates (no store, P >= {threshold:.2f}): {int(out.flag_model_open.sum())}')
    print('importance:', [(i['feature'], round(i['mae_increase'], 2)) for i in importance])
    print('tourism check:', {k: (round(v, 3) if isinstance(v, float) else v) for k, v in tourism_check.items()})
    return report


if __name__ == '__main__':
    stage = sys.argv[1] if len(sys.argv) > 1 else ''
    if stage == 'split':
        split_summary(*make_split())
    elif stage == 'segments':
        segments_stage()
    elif stage == 'all':
        run_all()
    else:
        sys.exit(__doc__)
