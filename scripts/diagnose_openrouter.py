"""One synthetic OpenRouter schema request; never sends saved article text."""

import json
import os
import sys
import argparse
import re

import httpx

MODEL = 'inclusionai/ling-3.2-flash:free'
URL = 'https://openrouter.ai/api/v1/chat/completions'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--key-check', action='store_true')
    parser.add_argument('--model', default=MODEL)
    args = parser.parse_args(sys.argv[1:])
    if args.model != 'openrouter/free' and not args.model.endswith(':free'):
        parser.error('Only :free model IDs or openrouter/free are allowed in this diagnostic.')
    key = os.environ.get('OPENROUTER_API_KEY')
    if not key:
        raise SystemExit('Set OPENROUTER_API_KEY in this terminal first.')
    if args.key_check:
        try:
            response = httpx.get('https://openrouter.ai/api/v1/key',
                                 headers={'Authorization': f'Bearer {key}'}, timeout=20)
        except httpx.HTTPError as exc:
            print(f'Key-check transport failure: {type(exc).__name__}')
            return 1
        print(f'Key-check HTTP status: {response.status_code}')
        print('JSON response: ' + str('json' in response.headers.get('content-type', '').lower()))
        try:
            data = response.json()
        except ValueError:
            print('Key status: unavailable (non-JSON response)')
            return 1
        # Never print key metadata: it may identify the account or its settings.
        metadata = data.get('data', {}) if isinstance(data, dict) else {}
        print('Key accepted: ' + str(response.status_code == 200 and isinstance(metadata, dict)))
        if response.status_code == 200 and isinstance(metadata, dict):
            print('Free-tier key: ' + str(metadata.get('is_free_tier', 'unknown')))
            for field in ('usage_daily', 'limit_remaining'):
                value = metadata.get(field)
                if isinstance(value, (int, float)) and not isinstance(value, bool):
                    print(f'{field}: {value}')
        return 0 if response.status_code == 200 else 1
    schema = {'type': 'object', 'properties': {'answer': {'type': 'string'}},
              'required': ['answer'], 'additionalProperties': False}
    payload = {'model': args.model, 'messages': [{'role': 'user', 'content': 'Reply with the word test.'}],
               'max_tokens': 80, 'provider': {'require_parameters': True},
               'response_format': {'type': 'json_schema', 'json_schema': {
                   'name': 'synthetic_diagnostic', 'strict': True, 'schema': schema}}}
    print('One synthetic free-model request; no article text will be sent.')
    if input('Send it to OpenRouter? Type YES: ') != 'YES':
        return 1
    try:
        response = httpx.post(URL, headers={'Authorization': f'Bearer {key}'},
                              json=payload, timeout=45)
    except httpx.HTTPError as exc:
        print(f'Transport failure: {type(exc).__name__}')
        return 1
    print(f'HTTP status: {response.status_code}')
    retry_after = response.headers.get('retry-after', '')
    if retry_after.isdigit():
        print(f'Retry after seconds: {retry_after}')
    try:
        data = response.json()
    except ValueError:
        print('Response was not JSON.')
        return 1
    if response.status_code >= 400:
        error = data.get('error', {}) if isinstance(data, dict) else {}
        if not isinstance(error, dict):
            error = {}
        # The fixed synthetic request has no private article text. Do not print
        # arbitrary provider messages, which may contain account details.
        for field in ('code', 'type'):
            value = error.get(field)
            if isinstance(value, str) and value.replace('_', '').replace('-', '').isalnum() and len(value) <= 80:
                print(f'Error {field}: {value}')
        message = str(error.get('message', ''))
        # This request contains only a fixed synthetic prompt. Strip any
        # credential or account identifiers before showing the error detail.
        safe_message = message.replace(key, '[redacted]')
        safe_message = re.sub(r'sk-[A-Za-z0-9_-]+', '[redacted]', safe_message)
        safe_message = re.sub(r'\b[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}\b', '[redacted]', safe_message)
        safe_message = re.sub(r'https?://\S+', '[redacted]', safe_message)
        safe_message = re.sub(r'\b[A-Za-z0-9_-]{32,}\b', '[redacted]', safe_message)
        safe_message = re.sub(r'\s+', ' ', safe_message).strip()[:240]
        if safe_message:
            print('Error detail (redacted): ' + safe_message)
        message = message.lower()
        categories = ('schema', 'response_format', 'parameter', 'provider', 'model',
                      'privacy', 'credits', 'rate limit', 'free', 'capacity', 'quota',
                      'overload', 'unavailable', 'endpoint')
        matched = [word for word in categories if word in message]
        print('Error categories: ' + (', '.join(matched) if matched else 'not identified'))
        return 1
    choices = data.get('choices', []) if isinstance(data, dict) else []
    print('Chat choice returned: ' + str(len(choices) == 1))
    if len(choices) == 1:
        content = choices[0].get('message', {}).get('content', '')
        try:
            parsed = json.loads(content)
            print('Schema-shaped answer returned: ' + str(isinstance(parsed, dict) and
                                                        isinstance(parsed.get('answer'), str)))
        except (TypeError, ValueError):
            print('Schema-shaped answer returned: False')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
