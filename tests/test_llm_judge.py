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


def fake_chat_response(decision='relevant', score=3):
    return {'choices': [{'finish_reason': 'stop', 'message': {'content': json.dumps({
        'score': score, 'decision': decision, 'confidence': 'medium',
        'reason': 'The passage answers the question.'})}}]}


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


def test_full_article_text_is_used_or_rejected_explicitly(frozen_fixture):
    prepared = frozen_fixture['prepared.json']
    review_path = frozen_fixture['review.json']
    articles = json.loads(prepared.read_text(encoding='utf-8'))
    review = json.loads(review_path.read_text(encoding='utf-8'))
    articles[1]['body'] = 'Stock layout. ' * 600  # Longer than the old 6,000-character slice.
    review['articles'][1]['body_sha256'] = hashlib.sha256(articles[1]['body'].encode()).hexdigest()
    prepared.write_text(json.dumps(articles), encoding='utf-8')
    review_path.write_text(json.dumps(review), encoding='utf-8')
    example = judge.load_examples('search', 1, prepared)[0]
    assert example['payload']['destination_text'] == articles[1]['body']
    articles[1]['body'] = 'x' * (judge.MAX_ARTICLE_CHARS + 1)
    prepared.write_text(json.dumps(articles), encoding='utf-8')
    with pytest.raises(ValueError, match='no text was silently shortened'):
        judge.load_examples('search', 1, prepared)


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


@pytest.mark.parametrize('score,decision', [(0, 'distinct'), (1, 'distinct'),
                                            (2, 'partial_overlap'), (3, 'redundant')])
def test_overlap_three_way_decision_boundaries(score, decision):
    value = {'score': score, 'decision': decision, 'confidence': 'medium',
             'reason': 'The main reader questions and repeated information were compared.'}
    assert judge.validate(value, 'overlap') == value
    for other in {'distinct', 'partial_overlap', 'redundant'} - {decision}:
        with pytest.raises(ValueError, match='contradicts ordinal score'):
            judge.validate({**value, 'decision': other}, 'overlap')


def test_overlap_prompt_keeps_partial_overlap_separate_from_redundancy():
    example = {'id': 'O-A1-A2', 'task': 'overlap', 'payload': {
        'article_a_title': 'Broad energy guide', 'article_a_text': 'Seven factors, including night curtains.',
        'article_b_title': 'Night curtain guide', 'article_b_text': 'Detailed curtain operation.'}}
    system, user = judge.prompt(example, 1, 'dataset-hash')
    assert 'partial_overlap' in system and 'Only score 3 may be redundant' in system
    assert 'primary reader questions' in system
    assert 'Seven factors' in user and 'Detailed curtain operation' in user


def test_overlap_pilot_saves_partial_overlap_without_binary_metrics(tmp_path, frozen_fixture):
    output = tmp_path / 'overlap.jsonl'
    client = Client(fake_chat_response('partial_overlap', 2))
    args = ['--provider', 'openrouter', '--task', 'overlap', '--limit', '1',
            '--repetitions', '1', '--model', 'example/model:free',
            '--articles', str(frozen_fixture['prepared.json']), '--output', str(output),
            '--max-requests', '1', '--max-tokens', '10000', '--yes']
    assert judge.main(args, client=client) == 0
    row = json.loads(output.read_text(encoding='utf-8').splitlines()[0])
    report = json.loads(output.with_suffix('.report.json').read_text(encoding='utf-8'))
    assert row['judgement']['decision'] == 'partial_overlap' and row['rubric_version'] == judge.VERSION
    assert report['tasks']['overlap']['metrics']['note'] == 'No comparable independent binary overlap labels.'
    assert report['unresolved'] == [] and report['tasks']['overlap']['self_consistency'] is None


def test_openrouter_uses_separate_endpoint_and_strict_routing():
    client = Client(fake_chat_response())
    _, value = judge.request(client, 'example/model:free', 'rubric', 'article', 'search', provider='openrouter')
    assert value['decision'] == 'relevant'
    url, payload = client.calls[0]
    assert url == 'https://openrouter.ai/api/v1/chat/completions'
    assert payload['provider'] == {'require_parameters': True}
    assert payload['response_format']['type'] == 'json_schema'
    assert payload['response_format']['json_schema']['strict'] is True
    assert payload['max_tokens'] == judge.OPENROUTER_OUTPUT_TOKENS
    assert payload['messages'][0]['role'] == 'system'
    with pytest.raises(judge.MalformedResponse):
        judge.request(Client({'choices': []}), 'example/model:free', 'rubric', 'article',
                      'search', provider='openrouter')


def test_saved_complete_response_can_be_revalidated_without_api_call(tmp_path):
    raw = fake_chat_response()
    value = json.loads(raw['choices'][0]['message']['content'])
    value['reason'] = 'Evidence from the supplied passage. ' * 18
    raw['choices'][0]['message']['content'] = json.dumps(value)
    path = tmp_path / 'saved.jsonl'
    row = {'example_id': 'one', 'task': 'search', 'model': 'mock:free', 'repetition': 1,
           'error_type': 'MalformedResponse',
           'judgement': None, 'raw_response': raw}
    path.write_text(json.dumps(row) + '\n', encoding='utf-8')
    rows = judge.recover_saved_responses(path, {('one', 1): row},
                                          [{'id': 'one', 'task': 'search'}], 'openrouter')
    assert rows['one', 1]['judgement']['reason'] == value['reason']
    assert rows['one', 1]['recovered_locally'] is True
    assert len(path.read_text(encoding='utf-8').splitlines()) == 2


def test_openrouter_dry_run_and_provider_separated_output(tmp_path, frozen_fixture, monkeypatch):
    output = tmp_path / 'judge.jsonl'
    args = ['--provider', 'openrouter', '--task', 'search', '--limit', '1', '--repetitions', '1',
            '--model', 'example/model:free', '--articles', str(frozen_fixture['prepared.json']),
            '--output', str(output), '--max-requests', '1', '--max-tokens', '10000']
    client = Client(fake_chat_response())
    assert judge.main(args + ['--dry-run'], client=client) == 0
    assert not client.calls
    with pytest.raises(ValueError, match='OPENROUTER_API_KEY'):
        judge.main(args + ['--yes'])
    assert judge.main(args + ['--yes'], client=client) == 0
    row = json.loads(output.read_text(encoding='utf-8').splitlines()[0])
    assert row['provider'] == 'openrouter'
    with pytest.raises(ValueError, match='provider'):
        judge.read_output(output, row['dataset_hash'], row['model'], 'openai')
    with pytest.raises(SystemExit):
        judge.main(args[:args.index('--model')] + ['--model', 'example/paid'] + args[args.index('--articles'):])


def test_dry_run_and_resume_do_not_call_api(tmp_path, frozen_fixture, capsys):
    output = tmp_path / 'judge.jsonl'
    client = Client(fake_response())
    args = ['--task', 'search', '--limit', '1', '--repetitions', '1', '--model', 'mock-model',
            '--articles', str(frozen_fixture['prepared.json']),
            '--output', str(output), '--max-requests', '1', '--max-tokens', '10000']
    assert judge.main(args + ['--dry-run'], client=client) == 0
    assert not client.calls and not output.exists()
    assert judge.main(args + ['--yes'], client=client) == 0
    assert len(client.calls) == 1
    printed = capsys.readouterr().out
    assert 'Decision: relevant | Score: 3/3 | Confidence: medium' in printed
    assert 'Reason: The passage answers the question.' in printed
    assert 'Arrange frozen stock' not in printed
    assert judge.main(args + ['--yes'], client=client) == 0
    assert len(client.calls) == 1
    assert 'Decision:' not in capsys.readouterr().out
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


def test_single_judgement_cannot_measure_self_consistency():
    examples = [{'id': 'one', 'task': 'search'}]
    rows = {('one', 1): {'example_id': 'one', 'judgement': {'score': 3, 'decision': 'relevant'}}}
    outcome = judge.aggregate(rows, examples)['one']
    assert outcome['decision'] == 'relevant'
    assert outcome['self_consistent'] is None and outcome['agreement'] is None


def test_search_and_link_metrics_use_matching_decision_words(monkeypatch):
    monkeypatch.setattr(judge, 'human_labels', lambda: {
        'search-good': 'useful', 'search-bad': 'not_useful',
        'link-good': 'useful', 'link-bad': 'not_useful',
    })
    search = [{'id': 'search-good', 'task': 'search'}, {'id': 'search-bad', 'task': 'search'}]
    link = [{'id': 'link-good', 'task': 'link'}, {'id': 'link-bad', 'task': 'link'}]
    outcomes = {'search-good': {'decision': 'relevant'}, 'search-bad': {'decision': 'not_relevant'},
                'link-good': {'decision': 'useful'}, 'link-bad': {'decision': 'not_useful'}}
    for examples, task in ((search, 'search'), (link, 'link')):
        result = judge.metrics(examples, outcomes, task)
        assert result['eligible'] == 2 and result['accuracy'] == 1
        assert result['macro_f1'] == 1 and result['cohens_kappa'] == 1
        assert sum(result['confusion_matrix'][name][name] for name in judge.DECISIONS[task][:2]) == 2


def test_search_report_does_not_flag_matching_screened_label(tmp_path, frozen_fixture):
    frozen_fixture['human.csv'].write_text(
        'review_origin,decision,item_id\n'
        'user_decision_after_ai_screening,useful,C-R01-A2\n', encoding='utf-8')
    output = tmp_path / 'judge.jsonl'
    args = ['--task', 'search', '--limit', '1', '--repetitions', '1', '--model', 'mock-model',
            '--articles', str(frozen_fixture['prepared.json']), '--output', str(output),
            '--max-requests', '1', '--max-tokens', '10000', '--yes']
    assert judge.main(args, client=Client(fake_response('relevant', 3))) == 0
    report = json.loads(output.with_suffix('.report.json').read_text(encoding='utf-8'))
    assert report['tasks']['search']['metrics']['eligible'] == 1
    assert report['tasks']['search']['metrics']['accuracy'] == 1
    assert report['disagreements'] == []


def test_report_only_recalculates_without_api_or_changing_raw_output(tmp_path, frozen_fixture, monkeypatch):
    frozen_fixture['human.csv'].write_text(
        'review_origin,decision,item_id\n'
        'user_decision_after_ai_screening,useful,C-R01-A2\n', encoding='utf-8')
    output = tmp_path / 'judge.jsonl'
    args = ['--task', 'search', '--limit', '1', '--repetitions', '1', '--model', 'mock-model',
            '--articles', str(frozen_fixture['prepared.json']), '--output', str(output),
            '--max-requests', '1', '--max-tokens', '10000']
    assert judge.main(args + ['--yes'], client=Client(fake_response('relevant', 3))) == 0
    raw_before = output.read_bytes()
    monkeypatch.delenv('OPENAI_API_KEY', raising=False)
    assert judge.main(args + ['--report-only']) == 0
    assert output.read_bytes() == raw_before
    report = json.loads(output.with_suffix('.report.json').read_text(encoding='utf-8'))
    assert report['tasks']['search']['metrics']['accuracy'] == 1
    assert report['tasks']['search']['self_consistency'] is None
    assert report['disagreements'] == []
    args[args.index('--limit') + 1] = '2'  # Include a second, unresolved example.
    assert judge.main(args + ['--report-only']) == 0
    report = json.loads(output.with_suffix('.report.json').read_text(encoding='utf-8'))
    assert report['tasks']['search']['examples'] == 2
    assert len(report['unresolved']) == 1
    assert output.read_bytes() == raw_before


@pytest.mark.parametrize('old_version', ['judge-rubrics-v1', 'judge-rubrics-v2-full-articles'])
def test_old_rubric_output_requires_a_separate_file(tmp_path, old_version):
    output = tmp_path / 'old.jsonl'
    output.write_text(json.dumps({'dataset_hash': 'same', 'model': 'mock',
                                  'provider': 'openrouter', 'rubric_version': old_version,
                                  'example_id': 'one', 'repetition': 1, 'judgement': {'decision': 'relevant'}}) + '\n',
                      encoding='utf-8')
    with pytest.raises(ValueError, match='new --output file'):
        judge.read_output(output, 'same', 'mock', 'openrouter')
