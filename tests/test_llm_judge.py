import json
import hashlib

import pytest
import httpx

from scripts import llm_judge as judge


@pytest.fixture(autouse=True)
def frozen_fixture(tmp_path, monkeypatch):
    articles = [{'id': 'A1', 'title': 'Freezer layout', 'body': 'Arrange frozen stock in labelled baskets.', 'existing_links': []},
                {'id': 'A2', 'title': 'Stock rotation', 'body': 'Rotate frozen stock so older items remain accessible.', 'existing_links': []},
                {'id': 'A3', 'title': 'Display sizing', 'body': 'Measure the room before installing a display cabinet.', 'existing_links': []}]
    review = {'articles': [{'id': a['id'], 'body_sha256': hashlib.sha256(a['body'].encode()).hexdigest()} for a in articles],
              'cases': [{'id': 'R01', 'kind': 'related', 'query': 'How should I arrange stock?',
                         'criterion': 'Practical organisation', 'source_id': None},
                        {'id': 'L01', 'kind': 'internal_link', 'query': '',
                         'criterion': 'Helpful further reading', 'source_id': 'A1'}]}
    results = {'cases': [{'id': case['id'], 'kind': case['kind'],
                          'results': {'embeddings': {'ranking': [{'id': 'A2'}, {'id': 'A3'}]},
                                      'tfidf': {'ranking': [{'id': 'A3'}, {'id': 'A2'}]}}}
                         for case in review['cases']],
               'overlap_rankings': {'embeddings': [{'left': 'A1', 'right': 'A3'}],
                                    'tfidf': [{'left': 'A1', 'right': 'A3'}]}}
    paths = {name: tmp_path / name for name in ('review.json', 'results.json', 'prepared.json', 'human.csv')}
    paths['review.json'].write_text(json.dumps(review), encoding='utf-8')
    paths['results.json'].write_text(json.dumps(results), encoding='utf-8')
    paths['prepared.json'].write_text(json.dumps(articles), encoding='utf-8')
    paths['human.csv'].write_text('review_origin,decision,item_id\n', encoding='utf-8')
    for key, path in [('REVIEW', paths['review.json']), ('RESULTS', paths['results.json']),
                      ('PREPARED', paths['prepared.json']), ('HUMAN', paths['human.csv'])]:
        monkeypatch.setattr(judge, key, path)
    return paths


def fake_response(decision='relevant', score=3):
    return {'status': 'completed', 'output': [{'type': 'message', 'content': [
        {'type': 'output_text', 'text': json.dumps({'score': score, 'decision': decision,
                                                   'confidence': 'medium', 'reason': 'The passage answers the question.'})}]}]}


class Reply:
    status_code = 200

    def __init__(self, data):
        self.data = data

    def raise_for_status(self):
        pass

    def json(self):
        return self.data


class Client:
    def __init__(self, data):
        self.data = data
        self.calls = []

    def post(self, url, json):
        self.calls.append((url, json))
        return Reply(self.data)


def test_frozen_text_and_blind_prompt(frozen_fixture):
    examples = judge.load_examples('search', 1, frozen_fixture['prepared.json'])
    assert examples and 'destination_text' in examples[0]['payload']
    system, user = judge.prompt(examples[0], 1, 'hash')
    assert 'score' not in user and 'ranking' not in user and 'review_status' not in user
    assert 'answers' in system
    pilot = judge.load_examples('all', 20, frozen_fixture['prepared.json'])
    assert len(pilot) == 5 and {e['task'] for e in pilot} == set(judge.TASKS)


def test_structured_response_and_malformed_rejected():
    client = Client(fake_response())
    raw, value = judge.request(client, 'mock-model', 'rubric', 'article', 'search')
    assert raw == fake_response() and value['decision'] == 'relevant'
    assert client.calls[0][1]['store'] is False
    assert client.calls[0][1]['text']['format']['type'] == 'json_schema'
    with pytest.raises(ValueError):
        judge.validate({'score': 0, 'decision': 'relevant', 'confidence': 'high', 'reason': 'Wrong'}, 'search')
    with pytest.raises(judge.MalformedResponse) as exc:
        judge.request(Client({'status': 'completed', 'output': []}), 'mock', 'rubric', 'article', 'search')
    assert exc.value.raw['output'] == []


def test_dry_run_and_resume_do_not_call_api(tmp_path, frozen_fixture):
    output = tmp_path / 'judge.jsonl'
    client = Client(fake_response())
    args = ['--task', 'search', '--limit', '1', '--repetitions', '1', '--model', 'mock-model',
            '--articles', str(frozen_fixture['prepared.json']),
            '--output', str(output), '--max-requests', '1', '--max-tokens', '10000']
    assert judge.main(args + ['--dry-run'], client=client) == 0
    assert not client.calls and not output.exists()
    assert judge.main(args + ['--yes'], client=client) == 0
    assert len(client.calls) == 1
    assert judge.main(args + ['--yes'], client=client) == 0
    assert len(client.calls) == 1
    row = json.loads(output.read_text(encoding='utf-8').splitlines()[0])
    assert row['raw_response'] == fake_response()
    assert row['dataset_hash'] and row['rubric_version'] == judge.VERSION


def test_budget_rejects_before_requests(tmp_path, frozen_fixture):
    client = Client(fake_response())
    with pytest.raises(ValueError, match='budget'):
        judge.main(['--task', 'search', '--limit', '2', '--repetitions', '1', '--model', 'mock',
                    '--articles', str(frozen_fixture['prepared.json']),
                    '--output', str(tmp_path / 'out.jsonl'), '--max-requests', '1', '--yes'], client=client)
    assert not client.calls


def test_retry_cannot_exceed_actual_request_budget():
    client = Client({'status': 'completed', 'output': []})
    with pytest.raises(judge.MalformedResponse):
        judge.request(client, 'mock', 'rubric', 'article', 'search',
                      {'requests': 1, 'tokens': 10000})
    assert len(client.calls) == 1


def test_retryable_http_failure_is_preserved_when_budget_allows_one_call(tmp_path, frozen_fixture):
    class LimitedClient(Client):
        def post(self, url, json):
            self.calls.append((url, json))
            request = httpx.Request('POST', url)
            return httpx.Response(429, request=request,
                                  json={'error': {'code': 'rate_limit_exceeded',
                                                  'type': 'rate_limit_error'}})

    output = tmp_path / 'limited.jsonl'
    client = LimitedClient(None)
    assert judge.main(['--task', 'search', '--limit', '1', '--repetitions', '1',
                       '--model', 'mock-model', '--articles', str(frozen_fixture['prepared.json']),
                       '--output', str(output), '--max-requests', '1',
                       '--max-tokens', '10000', '--yes'], client=client) == 1
    row = json.loads(output.read_text(encoding='utf-8').splitlines()[0])
    assert row['http_status'] == 429 and row['api_error_code'] == 'rate_limit_exceeded'
    assert len(client.calls) == 1


def test_http_failure_records_only_safe_status_and_exits_nonzero(tmp_path, frozen_fixture):
    class DeniedReply:
        status_code = 403

        def raise_for_status(self):
            request = httpx.Request('POST', 'https://api.openai.com/v1/responses')
            raise httpx.HTTPStatusError('private upstream detail', request=request,
                                        response=httpx.Response(403, request=request,
                                            json={'error': {'code': 'invalid_json_schema',
                                                            'type': 'invalid_request_error',
                                                            'param': 'text.format.schema',
                                                            'message': 'SECRET ARTICLE TEXT'}}))

    class DeniedClient(Client):
        def post(self, url, json):
            self.calls.append((url, json))
            return DeniedReply()

    output = tmp_path / 'failed.jsonl'
    client = DeniedClient(None)
    args = ['--task', 'search', '--limit', '1', '--repetitions', '1', '--model', 'mock-model',
            '--articles', str(frozen_fixture['prepared.json']), '--output', str(output),
            '--max-requests', '1', '--max-tokens', '10000', '--yes']
    assert judge.main(args, client=client) == 1
    row = json.loads(output.read_text(encoding='utf-8').splitlines()[0])
    assert row['http_status'] == 403 and row['error_type'] == 'HTTPStatusError'
    assert row['api_error_code'] == 'invalid_json_schema'
    assert row['api_error_param'] == 'text.format.schema'
    assert 'SECRET ARTICLE TEXT' not in output.read_text(encoding='utf-8')
    assert 'raw_response' not in row and row['judgement'] is None
    assert len(client.calls) == 1


def test_majority_and_unresolved():
    examples = [{'id': 'a', 'task': 'search'}]
    rows = {('a', n): {'example_id': 'a', 'judgement': {'score': s, 'decision': d}}
            for n, (s, d) in enumerate([(3, 'relevant'), (2, 'relevant'), (0, 'not_relevant')], 1)}
    outcome = judge.aggregate(rows, examples)['a']
    assert outcome['decision'] == 'relevant' and outcome['median_score'] == 2
    assert outcome['self_consistent'] is False
