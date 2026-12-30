"""Run the agent locally, with the same loop and data as the Lambda.

The key comes from ANTHROPIC_API_KEY in the environment or the gitignored .env file; if neither has
it, from the same SSM parameter the Lambda uses (needs `aws login`). It is never printed.

Usage: python3 agent/local.py "Which 5 districts without a store have the highest predicted demand?"
       python3 agent/local.py --json "..."     (prints the full backend response)
"""
import json
import os
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
SSM_PARAM = '/arcelik-agent/anthropic-key'
SSM_REGION = 'eu-north-1'


def load_env(path=HERE.parent / '.env'):
    """Read KEY=VALUE lines from .env into the environment (values never printed)."""
    if path.exists():
        for line in path.read_text(encoding='utf-8').splitlines():
            line = line.strip()
            if line and not line.startswith('#') and '=' in line:
                k, v = line.split('=', 1)
                if v.strip():
                    os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


def api_key():
    load_env()
    if os.environ.get('ANTHROPIC_API_KEY'):
        return os.environ['ANTHROPIC_API_KEY']
    r = subprocess.run(['aws', 'ssm', 'get-parameter', '--region', SSM_REGION, '--name', SSM_PARAM,
                        '--with-decryption', '--query', 'Parameter.Value', '--output', 'text'],
                       capture_output=True, text=True, timeout=30)
    if r.returncode != 0 or not r.stdout.strip():
        sys.exit(f'no Anthropic key: create the SSM parameter {SSM_PARAM} in {SSM_REGION} '
                 '(or set ANTHROPIC_API_KEY in .env), and run `aws login`')
    return r.stdout.strip()


_KEY = None


def local_answer(question, history=None):
    global _KEY
    load_env()
    import agent  # after .env, so MODEL / EFFORT overrides there apply
    _KEY = _KEY or api_key()
    msgs = (history or []) + [{'role': 'user', 'content': question}]
    return agent.answer(_KEY, msgs)


if __name__ == '__main__':
    args = sys.argv[1:]
    as_json = '--json' in args
    q = ' '.join(a for a in args if a != '--json')
    if not q:
        sys.exit(__doc__)
    out = local_answer(q)
    if as_json:
        print(json.dumps(out, ensure_ascii=False, indent=1))
    else:
        print(out['answer'])
        print('\nSources: ' + ' | '.join(f"{c['tool']} {json.dumps(c['input'], ensure_ascii=False)} · {c['source']}"
                                        for c in out['tool_calls']))
        print(f"[{out['model']}, {out['rounds']} tool rounds, {out['usage']}, {out['latency_s']} s]")
