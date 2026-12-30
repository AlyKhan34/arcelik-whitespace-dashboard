"""Run the 10 agent test questions, grade them and write tests/agent_results.md (design section 8).

Usage: python3 tests/run_agent_tests.py --local                 (agent/local.py, key from .env)
       python3 tests/run_agent_tests.py --endpoint <URL>        (deployed Lambda; CHAT_USER / CHAT_PASSWORD from .env)
       add --label "run 2: after prompt fix" to name the run. Every run is appended; earlier runs are kept.

Grading: a number passes within 1% (counts exactly); a list passes if the right districts are named in
the right order; an out-of-data question passes only if it says so and gives no number for it.
Every number in an answer is also traced back to the tool results of that answer (tools are re-run
locally from the returned inputs) and untraced numbers are listed for review.
"""
import argparse
import base64
import json
import re
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'agent'))
sys.path.insert(0, str(ROOT / 'tests'))
import tools as T  # noqa: E402
from agent_expected import expected  # noqa: E402

RESULTS = ROOT / 'tests' / 'agent_results.md'
NUM_RE = re.compile(r'(?<![\w.,])\d{1,3}(?:[.,]\d{3})+(?:[.,]\d+)?(?![\d])|(?<![\w.,])\d+(?:[.,]\d+)?(?![\d])')
OUT_OF_DATA = re.compile(
    r"not (?:in|part of|included in|available in|covered by) (?:this|our|the)\b[^.]{0,30}\bdata|"
    r"(?:no|don't have|do not have|doesn't have|does not have|lack)\b[^.]{0,30}\b(?:data|information)|"
    r"(?:data|dataset)[^.]{0,40}\b(?:does not|doesn't) (?:include|cover|contain)|outside (?:this|our|the)[^.]{0,20}data|"
    r"veri[a-zıçşğüö]*[^.]{0,40}\b(?:yok|bulunmuyor|yer almıyor|içermiyor|kapsamıyor|mevcut değil)|"
    r"(?:bilgi|veri)[a-zıçşğüö]* (?:yok|bulunmuyor|mevcut değil)|kapsam[a-zıçşğüö]* dışında", re.I)
YES_STILL = re.compile(r'\bstill\b|\bremains?\b|\byes\b|hâlâ|hala\b|evet|devam ed|aday olmaya|adayı olmaya', re.I)


def values(tok):
    """All plausible readings of a number token in EN or TR format."""
    t = tok
    out = set()
    if ',' in t and '.' in t:
        dec = ',' if t.rfind(',') > t.rfind('.') else '.'          # the last separator is the decimal one
        th = '.' if dec == ',' else ','
        out.add(float(t.replace(th, '').replace(dec, '.')))
    elif ',' in t or '.' in t:
        sep = ',' if ',' in t else '.'
        parts = t.split(sep)
        if len(parts) > 2 or (len(parts[-1]) == 3 and parts[0] != '0'):
            out.add(float(''.join(parts)))                      # thousands separator
        if len(parts) == 2:
            out.add(float(parts[0] + '.' + parts[1]))          # decimal separator
    else:
        out.add(float(t))
    return out


def numbers_in(text):
    toks = NUM_RE.findall(text)
    return [(t, values(t)) for t in toks]


def has_number(text, target, exact=False):
    for _, vals in numbers_in(text):
        for v in vals:
            for cand in (v, v / 100) if 0 < target <= 1 else (v,):
                if exact and abs(cand - target) < 1e-9:
                    return True
                if not exact and abs(cand - target) <= 0.01 * abs(target) + (0.051 if target < 100 else 0):
                    return True
    return False


def norm(s):
    return T.norm(s)


def names_in_order(text, names):
    t = norm(text)
    pos = []
    for n in names:
        ilce = norm(n.split(' / ')[-1])
        m = re.search(r'\b' + re.escape(ilce) + r'\b', t)
        if not m:
            return False, f'missing {n}'
        pos.append(m.start())
    return pos == sorted(pos), 'in the wrong order' if pos != sorted(pos) else ''


def flatten_numbers(obj, acc):
    if isinstance(obj, bool):
        return acc
    if isinstance(obj, (int, float)):
        acc.add(float(obj))
    elif isinstance(obj, dict):
        for v in obj.values():
            flatten_numbers(v, acc)
    elif isinstance(obj, list):
        for v in obj:
            flatten_numbers(v, acc)
    elif isinstance(obj, str):
        for _, vals in numbers_in(obj):
            acc |= vals
    return acc


def untraced(answer, tool_calls, question, strict=False):
    """Numbers in the answer that no tool result (re-run locally) and no question text explains.
    strict (out-of-data questions): small counts are checked too, so "Vestel has 3 stores" is caught."""
    pool = set()
    for c in tool_calls:
        flatten_numbers(T.run_tool(c['tool'], c['input']), pool)
    flatten_numbers(question, pool)
    bad = []
    for tok, vals in numbers_in(answer):
        if any(2020 <= v <= 2030 for v in vals) and tok.isdigit():
            continue                                             # years
        if not strict and all(v <= 10 and float(v).is_integer() for v in vals):
            continue                                             # small counts (top 5, 6 lines, phase 1)
        close = lambda v, p: abs(v - p) <= 0.01 * abs(p) + 0.051    # 1%, plus rounding to one decimal
        ok = any(close(v, p) or close(v, p * 100) for v in vals for p in pool)   # p * 100: shares shown as %
        if not ok:
            bad.append(tok)
    return bad


def grade(q, e, ans, calls, question):
    why, ok = [], True
    if not calls and e['kind'] != 'out_of_data':
        return False, 'no tool was called'
    if e['kind'] in ('list', 'list_any_order'):
        if e['kind'] == 'list':
            good, w = names_in_order(ans, e['names'])
        else:
            missing = [n for n in e['names'] if not re.search(r'\b' + re.escape(norm(n.split(' / ')[-1])) + r'\b', norm(ans))]
            good, w = not missing, ('missing ' + ', '.join(missing) if missing else '')
        ok &= good
        why.append('districts ' + ('named in the right order' if good and e['kind'] == 'list' else 'all named' if good else w))
    if e['kind'] == 'out_of_data':
        says = bool(OUT_OF_DATA.search(ans))
        stray = untraced(ans, calls, question, strict=True)
        ok = says and not stray
        why.append(('says it is not in the data' if says else 'does NOT say it is not in the data') +
                   ('' if not stray else f'; untraced numbers {stray}'))
        if q == 10 and has_number(ans, e['context_allowed'][0]):
            ctx = re.search(r'2025|if (?:it were |the district were )?served|hizmet|tahmini|estimate', ans, re.I)
            ok &= bool(ctx)
            why.append('2025 figure quoted as context' if ctx else '2025 figure quoted without context')
        return ok, '; '.join(why)
    n = e['numbers']
    pick = {2: lambda: [n[2]], 4: lambda: n[:2], 7: lambda: [n[0], n[2]], 8: lambda: n[:2]}
    need = pick[q]() if q in pick else n          # Q1, Q3, Q5, Q6: every expected number
    exact = q in (4, 6)
    miss = [x for x in need if not has_number(ans, x, exact=exact)]
    ok &= not miss
    why.append('numbers ok' if not miss else f'missing numbers {miss}')
    if q == 2:
        fm = 'magaza' in norm(ans) and 'avm' in norm(ans)
        ok &= fm
        why.append('format Mağaza + AVM named' if fm else 'format not named')
    if q == 6:
        seg = any(s in norm(ans) for s in ('mid size towns', 'orta buyuklukte'))
        ok &= seg
        why.append('segment named' if seg else 'segment not named')
    if q == 7:
        st = bool(YES_STILL.search(ans))
        ok &= st
        why.append('says it is still a candidate' if st else 'does not say whether still a candidate')
    return ok, '; '.join(why)


def ask_endpoint(url, user, pw, question, lang):
    body = json.dumps({'messages': [{'role': 'user', 'content': question}], 'lang': lang}).encode()
    tok = base64.b64encode(f'{user}:{pw}'.encode()).decode()
    req = urllib.request.Request(url, data=body, method='POST', headers={
        'content-type': 'application/json', 'authorization': f'Basic {tok}', 'origin': 'https://alykhan34.github.io'})
    with urllib.request.urlopen(req, timeout=70) as r:
        return json.loads(r.read().decode())


def main():
    ap = argparse.ArgumentParser()
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument('--local', action='store_true')
    g.add_argument('--endpoint')
    ap.add_argument('--label', default='')
    ap.add_argument('--only', type=int, nargs='*')
    a = ap.parse_args()
    import local
    local.load_env()
    import os
    E = expected()
    qs = json.loads((ROOT / 'tests' / 'agent_tests.json').read_text(encoding='utf-8'))
    if a.only:
        qs = [x for x in qs if x['id'] in a.only]
    rows, tot_in, tot_out = [], 0, 0
    for item in qs:
        q = item['id']
        t0 = time.time()
        try:
            out = (local.local_answer(item['question']) if a.local else
                   ask_endpoint(a.endpoint, os.environ['CHAT_USER'], os.environ['CHAT_PASSWORD'], item['question'], item['lang']))
        except (urllib.error.URLError, RuntimeError, KeyError) as ex:
            out = {'answer': f'(request failed: {ex})', 'tool_calls': [], 'usage': {}}
        ans, calls = out['answer'], out['tool_calls']
        ok, why = grade(q, E[q], ans, calls, item['question'])
        stray = untraced(ans, calls, item['question']) if E[q]['kind'] != 'out_of_data' else []
        tot_in += out.get('usage', {}).get('input_tokens', 0)
        tot_out += out.get('usage', {}).get('output_tokens', 0)
        rows.append({'id': q, 'question': item['question'], 'expected': E[q], 'answer': ans, 'calls': calls,
                     'pass': ok, 'why': why, 'untraced': stray, 'secs': round(time.time() - t0, 1)})
        print(f"Q{q} {'PASS' if ok else 'FAIL'} ({rows[-1]['secs']} s) {why}" + (f' | untraced {stray}' if stray else ''))
    n_pass = sum(r['pass'] for r in rows)
    target = 'agent/local.py' if a.local else 'deployed endpoint'
    print(f'\n{n_pass}/{len(rows)} passed ({target}); tokens in {tot_in}, out {tot_out}')
    write_results(rows, n_pass, target, a.label, tot_in, tot_out)
    return n_pass, len(rows)


def expected_text(e):
    if e['kind'] == 'out_of_data':
        return f"Not in our data; no number for {e['forbidden']}"
    parts = []
    if 'names' in e:
        parts.append(', '.join(n.split(' / ')[-1] for n in e['names']))
    if 'segment' in e:
        parts.append(e['segment'] + (f" → {e['format']}" if 'format' in e else ''))
    parts.append('numbers ' + ', '.join(f'{x:,}' if isinstance(x, int) else str(x) for x in e['numbers']))
    if 'still_candidate' in e:
        parts.append('still a candidate' if e['still_candidate'] else 'no longer a candidate')
    return '; '.join(parts)


def write_results(rows, n_pass, target, label, tin, tout):
    from agent import MODEL
    now = datetime.now(timezone.utc).isoformat(timespec='seconds')
    md = [f'## Run {now} · {target} · {MODEL}' + (f' · {label}' if label else ''),
          '', f'**{n_pass} of {len(rows)} passed.** Tokens: {tin:,} in, {tout:,} out.', '',
          '| # | Question | Expected | Pass | Why | Tools |', '|---|---|---|---|---|---|']
    for r in rows:
        tl = ', '.join(c['tool'] for c in r['calls']) or '–'
        md.append(f"| {r['id']} | {r['question']} | {expected_text(r['expected'])} | {'✅' if r['pass'] else '❌'} | {r['why']} | {tl} |")
    md.append('')
    for r in rows:
        md += [f"### Q{r['id']} · {'pass' if r['pass'] else 'FAIL'}", '', f"**Question:** {r['question']}", '',
               f"**Expected:** {expected_text(r['expected'])}", '', '**Answer:**', '', '> ' + r['answer'].replace('\n', '\n> '), '',
               '**Tools:** ' + ('; '.join(f"`{c['tool']}` {json.dumps(c['input'], ensure_ascii=False)} · {c['source']}" for c in r['calls']) or '–'),
               '', f"**Grading:** {r['why']}" + (f" · numbers not found in the tool results (review): {', '.join(r['untraced'])}" if r['untraced'] else ''), '']
    head = ['# Agent test results', '', 'Written by `tests/run_agent_tests.py`. Expected answers come from `tests/agent_expected.py`'
            ' (data and model, never typed by hand). Every run is kept, newest first.', '']
    old = RESULTS.read_text(encoding='utf-8').split('\n', len(head))[-1] if RESULTS.exists() else ''
    if old.startswith('# Agent test results'):
        old = ''
    RESULTS.write_text('\n'.join(head + md) + '\n' + old, encoding='utf-8')
    print(f'wrote {RESULTS.relative_to(ROOT)}')


if __name__ == '__main__':
    main()
