"""AWS Lambda entry point (Function URL): POST /chat with Basic auth -> agent answer.

Request:  {"messages": [{"role": "user", "content": "..."}, ...], "lang": "tr"}
Response: {"answer": "...", "tool_calls": [{"tool", "input", "source"}], "usage": {...}}
Errors:   {"error": "auth" | "bad_request" | "rate_limit" | "upstream" | "internal"} with 401/400/429/502/500.

The Anthropic key is read once per cold start from SSM Parameter Store (SecureString). The chat
password is checked against AUTH_HASH (SHA-256); neither the key nor the password is ever logged.
CORS is handled by the Function URL configuration (Terraform), not here.
"""
import base64
import hashlib
import hmac
import json
import os
import time

import agent

_KEY = None


def api_key():
    global _KEY
    if _KEY is None:
        import boto3  # in the Lambda Python runtime; nothing is shipped with the function
        ssm = boto3.client('ssm')
        _KEY = ssm.get_parameter(Name=os.environ['SSM_PARAM'], WithDecryption=True)['Parameter']['Value']
    return _KEY


def check_auth(headers):
    h = headers.get('authorization', '')
    if not h.lower().startswith('basic '):
        return False
    try:
        user, _, pw = base64.b64decode(h[6:].strip()).decode('utf-8').partition(':')
    except (ValueError, UnicodeDecodeError):
        return False
    ok_user = hmac.compare_digest(user.encode(), os.environ['AUTH_USER'].encode())
    ok_pw = hmac.compare_digest(hashlib.sha256(pw.encode()).hexdigest(), os.environ['AUTH_HASH'].lower())
    return ok_user and ok_pw


def reply(status, body):
    return {'statusCode': status, 'headers': {'content-type': 'application/json; charset=utf-8'},
            'body': json.dumps(body, ensure_ascii=False)}


def log(**kw):
    print(json.dumps(kw, ensure_ascii=False))


def lambda_handler(event, context):
    t0 = time.time()
    method = event.get('requestContext', {}).get('http', {}).get('method', 'POST')
    if method != 'POST':
        return reply(405, {'error': 'bad_request', 'message': 'use POST'})
    headers = {k.lower(): v for k, v in (event.get('headers') or {}).items()}
    if not check_auth(headers):
        log(event='auth_failed')
        return reply(401, {'error': 'auth', 'message': 'wrong username or password'})
    try:
        raw = event.get('body') or ''
        if event.get('isBase64Encoded'):
            raw = base64.b64decode(raw).decode('utf-8')
        if len(raw) > 40_000:
            return reply(400, {'error': 'bad_request', 'message': 'request too large'})
        req = json.loads(raw)
        out = agent.answer(api_key(), req.get('messages'))
    except (json.JSONDecodeError, AttributeError):
        return reply(400, {'error': 'bad_request', 'message': 'body must be JSON with a messages list'})
    except agent.AgentError as e:
        log(event='agent_error', code=e.code, detail=str(e)[:300])
        status = {'bad_request': 400, 'rate_limit': 429}.get(e.code, 502)
        msg = str(e) if e.code == 'bad_request' else ('busy, try again in a minute' if e.code == 'rate_limit' else 'the AI service did not answer')
        return reply(status, {'error': e.code, 'message': msg})
    except Exception as e:  # noqa: BLE001  (logged; the page gets no internals)
        log(event='internal_error', kind=type(e).__name__)
        return reply(500, {'error': 'internal', 'message': 'something went wrong'})
    question = req['messages'][-1].get('content', '')[:500]
    log(event='chat', question=question, lang=req.get('lang'), tools=[c['tool'] for c in out['tool_calls']],
        usage=out['usage'], rounds=out['rounds'], stop=out['stop_reason'], latency_s=round(time.time() - t0, 2))
    return reply(200, {'answer': out['answer'], 'tool_calls': [{k: c[k] for k in ('tool', 'input', 'source')} for c in out['tool_calls']],
                       'usage': out['usage']})
