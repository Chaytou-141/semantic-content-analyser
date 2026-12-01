import httpx
import sys

from scripts import diagnose_openrouter


def test_synthetic_diagnostic_reports_category_without_message(monkeypatch, capsys):
    monkeypatch.setattr(sys, 'argv', ['diagnose_openrouter', '--model', 'baidu/ernie-5.5-flash-preview:free'])
    monkeypatch.setenv('OPENROUTER_API_KEY', 'private-test-key')
    monkeypatch.setattr('builtins.input', lambda _: 'YES')
    calls = []

    def fake_post(url, headers, json, timeout):
        calls.append((url, headers, json))
        return httpx.Response(400, json={'error': {'message': 'Unsupported response_format for provider; secret private-test-key account someone@example.com'}})

    monkeypatch.setattr(diagnose_openrouter.httpx, 'post', fake_post)
    assert diagnose_openrouter.main() == 1
    output = capsys.readouterr().out
    assert 'response_format' in output and 'provider' in output
    assert 'private-test-key' not in output and 'someone@example.com' not in output
    assert 'Error detail (redacted):' in output
    assert calls[0][2]['messages'][0]['content'] == 'Reply with the word test.'
    assert calls[0][2]['model'] == 'baidu/ernie-5.5-flash-preview:free'


def test_synthetic_diagnostic_requires_confirmation(monkeypatch):
    monkeypatch.setattr(sys, 'argv', ['diagnose_openrouter', '--model', 'openrouter/free'])
    monkeypatch.setenv('OPENROUTER_API_KEY', 'private-test-key')
    monkeypatch.setattr('builtins.input', lambda _: 'NO')
    monkeypatch.setattr(diagnose_openrouter.httpx, 'post', lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError('called')))
    assert diagnose_openrouter.main() == 1


def test_key_check_reports_status_without_metadata_or_post(monkeypatch, capsys):
    monkeypatch.setenv('OPENROUTER_API_KEY', 'private-test-key')
    monkeypatch.setattr(sys, 'argv', ['diagnose_openrouter', '--key-check'])
    monkeypatch.setattr(diagnose_openrouter.httpx, 'get', lambda *args, **kwargs: httpx.Response(
        200, json={'data': {'label': 'private-account-label', 'limit': 123}}))
    monkeypatch.setattr(diagnose_openrouter.httpx, 'post', lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError('POST called')))
    assert diagnose_openrouter.main() == 0
    output = capsys.readouterr().out
    assert 'Key accepted: True' in output
    assert 'private-account-label' not in output and 'private-test-key' not in output
