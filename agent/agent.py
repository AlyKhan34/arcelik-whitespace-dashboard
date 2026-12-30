"""Agent loop shared by the Lambda (handler.py) and the local runner (local.py). Stdlib only.

Calls the Anthropic Messages API over HTTPS with the tools in tools.py, at most MAX_ROUNDS tool
rounds per question, and returns {answer, tool_calls, usage} (design_phase3.md section 7).
"""
import json
import os
import time
import urllib.error
import urllib.request
from pathlib import Path

import tools

API_URL = 'https://api.anthropic.com/v1/messages'
API_VERSION = '2026-10-21'
MODEL = os.environ.get('MODEL', 'claude-haiku-5-5')
MAX_TOKENS = int(os.environ.get('MAX_TOKENS', '4096'))   # thinking counts toward it, so not 1,024
EFFORT = os.environ.get('EFFORT', 'low')
MAX_ROUNDS = 6
MAX_QUESTION_CHARS = 500
MAX_HISTORY = 10                 # messages of earlier conversation kept (the question comes on top)
HTTP_TIMEOUT = 25
SYSTEM = (Path(__file__).resolve().parent / 'prompt.md').read_text(encoding='utf-8')


class AgentError(Exception):
    """An error the panel can show in plain words: code is one of bad_request, rate_limit, upstream."""

    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def clean_history(messages):
    """Keep the last MAX_HISTORY text turns, starting with a user turn, ending with the question."""
    if not isinstance(messages, list) or not messages:
        raise AgentError('bad_request', 'messages must be a non-empty list')
    out = []
    for m in messages:
        if not isinstance(m, dict) or m.get('role') not in ('user', 'assistant') or not isinstance(m.get('content'), str):
            raise AgentError('bad_request', 'each message needs role user/assistant and text content')
        text = m['content'].strip()
        if text:
            out.append({'role': m['role'], 'content': text})
    if not out or out[-1]['role'] != 'user':
        raise AgentError('bad_request', 'the last message must be the question')
    if len(out[-1]['content']) > MAX_QUESTION_CHARS:
        raise AgentError('bad_request', f'question longer than {MAX_QUESTION_CHARS} characters')
    out = out[-(MAX_HISTORY + 1):]
    while out and out[0]['role'] != 'user':
        out = out[1:]
    for m in out[:-1]:                                    # earlier turns: cap their length too
        m['content'] = m['content'][:2000]
    return out


def call_api(api_key, messages, tool_choice=None):
    body = {'model': MODEL, 'max_tokens': MAX_TOKENS, 'system': SYSTEM, 'tools': tools.TOOL_SPECS,
            'messages': messages, 'thinking': {'type': 'adaptive'}, 'output_config': {'effort': EFFORT}}
    if tool_choice:
        body['tool_choice'] = tool_choice
    data = json.dumps(body, ensure_ascii=False).encode('utf-8')
    headers = {'content-type': 'application/json', 'x-api-key': api_key, 'anthropic-version': API_VERSION}
    for attempt in range(3):
        req = urllib.request.Request(API_URL, data=data, headers=headers, method='POST')
        try:
            with urllib.request.urlopen(req, timeout=HTTP_TIMEOUT) as r:
                return json.loads(r.read().decode('utf-8'))
        except urllib.error.HTTPError as e:
            detail = e.read().decode('utf-8', 'replace')[:300]
            if e.code in (429, 500, 502, 503, 504, 529) and attempt < 2:
                time.sleep(float(e.headers.get('retry-after') or 2 * (attempt + 1)))
                continue
            if e.code == 429:
                raise AgentError('rate_limit', 'the AI service is busy, try again in a minute')
            raise AgentError('upstream', f'AI service error {e.code}: {detail}')
        except (urllib.error.URLError, TimeoutError) as e:
            if attempt < 2:
                time.sleep(2 * (attempt + 1))
                continue
            raise AgentError('upstream', f'AI service unreachable: {e}')


def text_of(resp):
    return '\n'.join(b['text'] for b in resp.get('content', []) if b.get('type') == 'text').strip()


def answer(api_key, messages):
    """Run the agent on a conversation; returns {answer, tool_calls, usage, rounds, stop_reason}."""
    msgs = clean_history(messages)
    calls, usage, t0 = [], {'input_tokens': 0, 'output_tokens': 0}, time.time()
    resp, rounds = None, 0
    for rnd in range(MAX_ROUNDS + 1):
        # after MAX_ROUNDS tool rounds, ask for an answer without more tools
        resp = call_api(api_key, msgs, tool_choice={'type': 'none'} if rnd == MAX_ROUNDS else None)
        for k in usage:
            usage[k] += int(resp.get('usage', {}).get(k, 0))
        if resp.get('stop_reason') != 'tool_use':
            break
        rounds += 1
        msgs.append({'role': 'assistant', 'content': resp['content']})   # unchanged, thinking blocks included
        results = []
        for b in resp['content']:
            if b.get('type') != 'tool_use':
                continue
            out = tools.run_tool(b['name'], b.get('input') or {})
            calls.append({'tool': b['name'], 'input': b.get('input') or {}, 'source': out.get('source', ''),
                          'error': out.get('error')})
            results.append({'type': 'tool_result', 'tool_use_id': b['id'],
                            'content': json.dumps(out, ensure_ascii=False), 'is_error': bool(out.get('error'))})
        msgs.append({'role': 'user', 'content': results})                 # all results in one message
    stop = resp.get('stop_reason')
    text = text_of(resp)
    if stop == 'refusal':
        text = 'I can only answer questions about this dashboard\'s district data. / Yalnızca bu panelin ilçe verisiyle ilgili sorulara yanıt verebilirim.'
    elif not text:
        text = 'No answer was produced; please rephrase the question. / Yanıt üretilemedi; soruyu farklı sorabilir misiniz?'
    return {'answer': text, 'tool_calls': calls, 'usage': usage, 'rounds': rounds,
            'stop_reason': stop, 'model': MODEL, 'latency_s': round(time.time() - t0, 2)}
