"""Offline tests for bounded, workspace-owned search-data suggestions."""

import base64
import io
from zipfile import ZipFile

from fastapi.testclient import TestClient

from semantic_analyser.api import create_app
from semantic_analyser.config import Settings
from semantic_analyser.content_ideas import ExportError, suggest_topics
from semantic_analyser.content_briefs import brief_for, valid_existing_url
from semantic_analyser.schemas import Article


QUERIES = 'Top queries,Clicks,Impressions,CTR,Position\nhow to choose a chest freezer,4,120,3%,8\nbest coffee machine,1,20,5%,10\n'
PAGES = ('Top pages,Clicks,Impressions,CTR,Position\n'
         'https://example.com/freezer,7,300,2%,9\n'
         'https://example.com/best-coffee-machines/,1,90,1%,11\n')
PLANNER = ('Keyword Stats\n1 November 2025 - 31 October 2026\n'
           'Keyword\tCurrency\tAvg. monthly searches\tCompetition\n'
           'chest freezer\tAUD\t500\tHigh\n'
           'coffee machine\tAUD\t5000\tHigh\n')


def page_report(page='https://example.com/freezer', extra=None):
    stream = io.BytesIO()
    with ZipFile(stream, 'w') as archive:
        archive.writestr('Filters.csv', f'Filter,Value\nSearch type,Web (text-based)\nPage,{page}\n')
        archive.writestr('Pages.csv', f'Top pages,Clicks,Impressions\n{page},7,300\n')
        archive.writestr('Queries.csv', 'Top queries,Clicks,Impressions,Position\nhow to choose a chest freezer,4,120,8\n')
        if extra:
            archive.writestr(extra, 'unexpected')
    return base64.b64encode(stream.getvalue()).decode()


def test_topic_candidates_use_both_sources_without_claiming_query_page_attribution():
    articles = [Article(id='A', title='Chest freezer organisation guide', body='Authorised text',
                        url='https://example.com/freezer')]
    result = suggest_topics(articles, QUERIES, PAGES, PLANNER)
    assert result['matched_query_count'] == 2
    assert result['candidates'][0]['query'] == 'how to choose a chest freezer'
    assert result['candidates'][0]['planner_match'] == 'related wording'
    assert result['candidates'][0]['planner_avg_monthly_searches'] == '500'
    assert result['candidates'][0]['related_articles'][0]['page_metrics'] == {'clicks': 7, 'impressions': 300}
    assert result['candidates'][1]['matching_page_urls'][0]['url'].endswith('/best-coffee-machines/')
    assert 'neither proves the page answers this query or received its traffic' in result['notice']


def test_incompatible_exports_are_rejected():
    try:
        suggest_topics([], QUERIES, PAGES, 'keyword,volume\nterm,100\n')
    except ExportError as error:
        assert 'incompatible columns' in str(error)
    else:
        raise AssertionError('Incompatible Planner export was accepted')


def test_mismatched_website_is_rejected():
    articles = [Article(id='A', title='Fridge guide', body='Authorised text', url='https://other.example/guide')]
    try:
        suggest_topics(articles, QUERIES, PAGES, PLANNER)
    except ExportError as error:
        assert 'do not match' in str(error)
    else:
        raise AssertionError('Search Console data for another site was accepted')


def test_unsafe_page_url_is_rejected_even_with_valid_site_row():
    articles = [Article(id='A', title='Fridge guide', body='Authorised text', url='https://example.com/freezer')]
    bad_pages = PAGES + 'javascript://example.com/attack,0,20,0%,10\n'
    try:
        suggest_topics(articles, QUERIES, bad_pages, PLANNER)
    except ExportError as error:
        assert 'unsupported URL' in str(error)
    else:
        raise AssertionError('Unsafe page URL was accepted')


def test_filtered_page_report_confirms_only_its_own_query_and_rejects_bad_zip():
    articles = [Article(id='A', title='Chest freezer guide', body='Authorised text',
                        url='https://example.com/freezer')]
    result = suggest_topics(articles, QUERIES, PAGES, PLANNER,
                            page_report_zip_base64=page_report())
    assert result['filtered_page_report']['query_count'] == 1
    assert result['candidates'][0]['confirmed_query_page'] == {
        'url': 'https://example.com/freezer', 'clicks': 4,
        'impressions': 120, 'average_position': '8'}
    assert result['candidates'][1]['confirmed_query_page'] is None
    for bad in [page_report('https://elsewhere.example/freezer'),
                page_report(extra='../unexpected.csv'), 'not-base64']:
        try:
            suggest_topics(articles, QUERIES, PAGES, PLANNER,
                           page_report_zip_base64=bad)
        except ExportError:
            pass
        else:
            raise AssertionError('Invalid filtered report was accepted')


def test_api_requires_revision_and_does_not_change_collection(client):
    before = client.get('/api/articles').json()
    payload = {'queries_csv': QUERIES, 'pages_csv': PAGES, 'planner_csv': PLANNER}
    response = client.post('/api/content-ideas', json=payload,
                           headers={'If-Match': before['collection_revision']})
    assert response.status_code == 200
    assert response.headers['cache-control'] == 'no-store'
    assert client.get('/api/articles').json() == before
    assert client.post('/api/content-ideas', json={**payload, 'planner_csv': ''}).status_code == 422
    assert client.post('/api/content-ideas', json=payload, headers={'If-Match': 'old'}).status_code == 409


def test_page_review_uses_only_imported_matching_pages(client):
    revision = client.get('/api/articles').json()['collection_revision']
    imported = client.post('/api/articles/import', json={'csv_text': (
        'id,title,body,url\nA,Best coffee machines,Choose a coffee machine for your cafe.,https://example.com/best-coffee-machines/\n')}, headers={'If-Match': revision})
    revision = imported.json()['collection_revision']
    headers = {'If-Match': revision}
    pages = PAGES + 'https://example.com/best-coffee-machine-guide/,0,10,0%,10\n'
    saved = client.post('/api/content-ideas/save', json={'queries_csv': QUERIES, 'pages_csv': pages, 'planner_csv': PLANNER}, headers=headers).json()
    identity = {'dataset_hash': saved['dataset_hash'], 'query': 'best coffee machine'}
    response = client.post('/api/content-ideas/page-review', json=identity, headers=headers)
    assert response.status_code == 200
    results = {page['url']: page['match'] for page in response.json()['pages']}
    assert 'coffee machine' in results['https://example.com/best-coffee-machines/']['passage'].lower()
    assert results['https://example.com/best-coffee-machine-guide/'] is None
    assert response.json()['collection_matches'][0]['id'] == 'A'
    assert {page['status'] for page in response.json()['pages']} == {'matched', 'not_imported'}
    assert client.post('/api/content-ideas/page-review', json={**identity, 'dataset_hash': '0' * 64}, headers=headers).status_code == 409


def test_visitor_workspaces_use_their_own_articles(tmp_path, engine):
    settings = Settings(database_path=tmp_path / 'local.sqlite3', workspace_mode='visitor',
                        visitor_root=tmp_path / 'visitors', password='', secret='test-secret-' * 4)
    app = create_app(settings, engine)
    with TestClient(app, headers={'X-Workspace-Request': 'true'}) as client:
        first = client.get('/api/session').cookies.get('semantic_visitor')
        second = client.get('/api/session', headers={'Cookie': ''}).cookies.get('semantic_visitor')
        assert first != second
        def call(cookie, path, data=None):
            headers = {'Cookie': f'semantic_visitor={cookie}'}
            revision = client.get('/api/articles', headers=headers).json()['collection_revision']
            if data is not None:
                headers['If-Match'] = revision
                return client.post(path, json=data, headers=headers)
            return client.get(path, headers=headers)
        csv_text = 'id,title,body,url\nA,Chest freezer organisation guide,Freezer article,https://example.com/freezer\n'
        assert call(first, '/api/articles/import', {'csv_text': csv_text}).status_code == 200
        payload = {'queries_csv': QUERIES, 'pages_csv': PAGES, 'planner_csv': PLANNER}
        a = call(first, '/api/content-ideas', payload).json()
        b = call(second, '/api/content-ideas', payload).json()
        assert a['matched_article_pages'] == 1 and b['matched_article_pages'] == 0
        assert a['candidates'][0]['related_articles'][0]['id'] == 'A'
        assert all(article['id'] != 'A' for article in b['candidates'][0]['related_articles'])


def test_saved_reports_decisions_restart_and_atomic_rejection(tmp_path, engine):
    settings = Settings(database_path=tmp_path / 'saved.sqlite3', password='', production=False)
    payload = {'queries_csv': QUERIES, 'pages_csv': PAGES, 'planner_csv': PLANNER,
               'queries_filename': 'Queries.csv', 'pages_filename': 'Pages.csv',
               'planner_filename': 'Keyword Stats.csv'}
    with TestClient(create_app(settings, engine), headers={'X-Workspace-Request': 'true'}) as client:
        revision = client.get('/api/articles').json()['collection_revision']
        headers = {'If-Match': revision}
        saved = client.post('/api/content-ideas/save', json=payload, headers=headers)
        assert saved.status_code == 200
        assert saved.headers['cache-control'] == 'no-store'
        result = saved.json()
        assert result['filenames']['planner'] == 'Keyword Stats.csv'
        assert result['topic_groups']
        query = result['candidates'][0]['query']
        choice = {'dataset_hash': result['dataset_hash'], 'query': query,
                  'decision': 'refresh', 'chosen': True, 'note': 'Inspect current page first.'}
        assert client.post('/api/content-ideas/decision', json=choice, headers=headers).status_code == 200
        assert client.post('/api/content-ideas/decision', json={**choice, 'chosen': False,
                           'query': 'invented topic'}, headers=headers).status_code == 422
        assert client.post('/api/content-ideas/decision', json={**choice, 'decision': 'hold'},
                           headers=headers).status_code == 422
        assert client.post('/api/content-ideas/save', json={**payload, 'planner_csv': 'bad'},
                           headers=headers).status_code == 422
        resumed = client.post('/api/content-ideas/saved', json={}, headers=headers).json()
        assert resumed['decisions'][query] == {'decision': 'refresh', 'chosen': True,
                                               'note': 'Inspect current page first.'}
    with TestClient(create_app(settings, engine), headers={'X-Workspace-Request': 'true'}) as restarted:
        resumed = restarted.post('/api/content-ideas/saved', json={}, headers=headers).json()
        assert resumed['saved'] and resumed['decisions'][query]['chosen']
        new_queries = QUERIES + 'best freezer guide,0,8,0%,20\n'
        replacement = restarted.post('/api/content-ideas/save',
                                     json={**payload, 'queries_csv': new_queries}, headers=headers).json()
        assert replacement['dataset_hash'] != result['dataset_hash']
        assert replacement['decisions'] == {}
        assert restarted.post('/api/content-ideas/decision', json=choice, headers=headers).status_code == 409
        assert restarted.post('/api/articles/reset', json={}, headers=headers).status_code == 200
        new_revision = restarted.get('/api/articles').json()['collection_revision']
        assert not restarted.post('/api/content-ideas/saved', json={},
                                  headers={'If-Match': new_revision}).json()['saved']


def test_saved_reports_are_private_to_visitor(tmp_path, engine):
    settings = Settings(database_path=tmp_path / 'local.sqlite3', workspace_mode='visitor',
                        visitor_root=tmp_path / 'visitors', password='', secret='test-secret-' * 4)
    app = create_app(settings, engine)
    with TestClient(app, headers={'X-Workspace-Request': 'true'}) as client:
        first = client.get('/api/session').cookies.get('semantic_visitor')
        second = client.get('/api/session', headers={'Cookie': ''}).cookies.get('semantic_visitor')
        def call(cookie, path, payload):
            headers = {'Cookie': f'semantic_visitor={cookie}'}
            revision = client.get('/api/articles', headers=headers).json()['collection_revision']
            return client.post(path, json=payload, headers={**headers, 'If-Match': revision})
        payload = {'queries_csv': QUERIES, 'pages_csv': PAGES, 'planner_csv': PLANNER}
        saved = call(first, '/api/content-ideas/save', payload)
        assert saved.status_code == 200
        assert call(second, '/api/content-ideas/saved', {}).json()['saved'] is False
        choice = {'dataset_hash': saved.json()['dataset_hash'], 'query': saved.json()['candidates'][0]['query'],
                  'decision': 'new', 'chosen': True, 'note': ''}
        assert call(second, '/api/content-ideas/decision', choice).status_code == 409
        assert call(first, '/api/content-ideas/decision', choice).status_code == 200
        assert call(second, '/api/content-ideas/saved', {}).json()['saved'] is False
        identity = {key: choice[key] for key in ('dataset_hash', 'query')}
        assert call(second, '/api/content-ideas/brief', identity).status_code == 409
        brief = call(first, '/api/content-ideas/brief', identity).json()
        assert brief['saved'] is False
        save_fields = {key: value for key, value in brief['fields'].items() if key != 'draft_body'}
        saved_plan = call(first, '/api/content-ideas/brief/save', {**identity, **save_fields})
        assert saved_plan.status_code == 200
        assert call(second, '/api/content-ideas/brief', identity).status_code == 409
        assert call(first, '/api/content-ideas/brief', identity).json()['saved'] is True
        assert call(second, '/api/content-ideas/brief/draft',
                    {**identity, 'plan_fingerprint': saved_plan.json()['plan_fingerprint'],
                     'draft_body': 'Private draft'}).status_code == 409


def test_content_brief_requires_saved_choice_and_preserves_evidence(tmp_path, engine):
    settings = Settings(database_path=tmp_path / 'brief.sqlite3', password='', production=False)
    payload = {'queries_csv': QUERIES, 'pages_csv': PAGES, 'planner_csv': PLANNER}
    with TestClient(create_app(settings, engine), headers={'X-Workspace-Request': 'true'}) as client:
        revision = client.get('/api/articles').json()['collection_revision']
        headers = {'If-Match': revision}
        saved = client.post('/api/content-ideas/save', json=payload, headers=headers).json()
        query = saved['candidates'][0]['query']
        identity = {'dataset_hash': saved['dataset_hash'], 'query': query}
        assert client.post('/api/content-ideas/brief', json=identity, headers=headers).status_code == 409
        choice = {**identity, 'decision': 'new', 'chosen': True, 'note': ''}
        assert client.post('/api/content-ideas/decision', json=choice, headers=headers).status_code == 200
        brief = client.post('/api/content-ideas/brief', json=identity, headers=headers).json()
        assert brief['query_evidence'] == {'clicks': 4, 'impressions': 120}
        assert brief['planner_evidence']['term'] == 'chest freezer'
        assert brief['fields']['meta_description'].startswith('Explore how to choose a chest freezer.')
        assert brief['fields']['slug'] == 'how-to-choose-a-chest-freezer'
        fields = {**{key: value for key, value in brief['fields'].items() if key != 'draft_body'},
                  'seo_title': 'Choosing a chest freezer',
                  'outline_notes': 'Verify existing coverage and reader needs.'}
        assert client.post('/api/content-ideas/brief/save', json={**identity, **fields}, headers=headers).status_code == 200
        assert client.post('/api/content-ideas/brief', json=identity, headers=headers).json()['fields'] == {**fields, 'draft_body': ''}
        assert client.post('/api/content-ideas/brief/save', json={**identity, **fields,
                           'existing_url': 'https://example.com/freezer'}, headers=headers).status_code == 422
        assert client.post('/api/content-ideas/decision', json={**choice, 'decision': 'hold', 'chosen': False},
                           headers=headers).status_code == 200
        assert client.post('/api/content-ideas/brief', json=identity, headers=headers).status_code == 409
        assert client.post('/api/content-ideas/decision', json=choice, headers=headers).status_code == 200
        assert client.post('/api/content-ideas/brief', json=identity, headers=headers).json()['saved'] is False
        changed = client.post('/api/content-ideas/save', json={**payload,
            'queries_csv': QUERIES + 'how to clean a chest freezer,1,30,3%,9\n'}, headers=headers)
        assert changed.status_code == 200
        assert changed.json()['dataset_hash'] != identity['dataset_hash']
        assert client.post('/api/content-ideas/brief', json=identity, headers=headers).status_code == 409


def test_refresh_brief_url_must_come_from_pages_report(tmp_path, engine):
    settings = Settings(database_path=tmp_path / 'refresh.sqlite3', password='', production=False)
    with TestClient(create_app(settings, engine), headers={'X-Workspace-Request': 'true'}) as client:
        revision = client.get('/api/articles').json()['collection_revision']
        headers = {'If-Match': revision}
        saved = client.post('/api/content-ideas/save', json={
            'queries_csv': QUERIES, 'pages_csv': PAGES, 'planner_csv': PLANNER,
            'page_report_zip_base64': page_report()}, headers=headers).json()
        identity = {'dataset_hash': saved['dataset_hash'], 'query': saved['candidates'][0]['query']}
        client.post('/api/content-ideas/decision', json={**identity, 'decision': 'refresh',
                    'chosen': True}, headers=headers)
        brief = client.post('/api/content-ideas/brief', json=identity, headers=headers).json()
        assert brief['fields']['existing_url'] == 'https://example.com/freezer'
        assert brief['confirmed_query_page']['clicks'] == 4
        fields = {**brief['fields'], 'existing_url': 'https://other.example/private'}
        assert client.post('/api/content-ideas/brief/save', json={**identity, **fields}, headers=headers).status_code == 422
        save_fields = {key: value for key, value in brief['fields'].items() if key != 'draft_body'}
        assert client.post('/api/content-ideas/brief/save', json={**identity, **save_fields,
                           'existing_url': 'https://example.com/not-in-report'}, headers=headers).status_code == 422
        assert client.post('/api/content-ideas/brief/save', json={**identity, **save_fields}, headers=headers).status_code == 200
        assert client.post('/api/articles/reset', json={}, headers=headers).status_code == 200
        assert client.post('/api/content-ideas/brief', json=identity,
                           headers={'If-Match': client.get('/api/articles').json()['collection_revision']}).status_code == 409


def test_brief_excludes_pages_from_another_host_in_a_mixed_export():
    candidate = suggest_topics([Article(id='A', title='Chest freezer guide', body='Text',
        url='https://example.com/freezer')], QUERIES,
        PAGES + 'https://other.example/chest-freezer,2,50,4%,10\n', PLANNER)['candidates'][0]
    brief = brief_for(candidate, 'refresh',
        PAGES + 'https://other.example/chest-freezer,2,50,4%,10\n', 'example.com')
    assert all('other.example' not in page for page in brief['available_page_urls'])
    assert valid_existing_url('https://example.com/freezer', brief['available_page_urls'])
    assert not valid_existing_url('https://other.example/chest-freezer', brief['available_page_urls'])


def test_pillar_plan_unlocks_draft_and_changing_pillar_clears_it(tmp_path, engine):
    settings = Settings(database_path=tmp_path / 'writing.sqlite3', password='', production=False)
    with TestClient(create_app(settings, engine), headers={'X-Workspace-Request': 'true'}) as client:
        revision = client.get('/api/articles').json()['collection_revision']
        headers = {'If-Match': revision}
        saved = client.post('/api/content-ideas/save', json={
            'queries_csv': QUERIES, 'pages_csv': PAGES, 'planner_csv': PLANNER}, headers=headers).json()
        identity = {'dataset_hash': saved['dataset_hash'], 'query': saved['candidates'][0]['query']}
        client.post('/api/content-ideas/decision', json={**identity, 'decision': 'new',
                    'chosen': True}, headers=headers)
        brief = client.post('/api/content-ideas/brief', json=identity, headers=headers).json()
        fields = {key: value for key, value in brief['fields'].items() if key != 'draft_body'}
        assert client.post('/api/content-ideas/brief/draft', json={
            **identity, 'plan_fingerprint': '0' * 24,
            'draft_body': 'Draft before a pillar'}, headers=headers).status_code == 409
        assert client.post('/api/content-ideas/brief/save', json={
            **identity, **fields, 'pillar_mode': 'existing', 'pillar_id': 'missing'},
            headers=headers).status_code == 422
        planned = client.post('/api/content-ideas/brief/save', json={
            **identity, **fields, 'pillar_mode': 'new', 'pillar_title': 'Chest freezer guide'},
            headers=headers)
        assert planned.status_code == 200
        fingerprint = planned.json()['plan_fingerprint']
        draft = '<script>alert(1)</script> is user text, not executable markup.'
        assert client.post('/api/content-ideas/brief/draft', json={
            **identity, 'plan_fingerprint': fingerprint, 'draft_body': draft},
            headers=headers).status_code == 200
        assert client.post('/api/content-ideas/brief', json=identity,
                           headers=headers).json()['fields']['draft_body'] == draft
        assert client.post('/api/content-ideas/brief/save', json={
            **identity, **fields, 'pillar_mode': 'new', 'pillar_title': 'Chest freezer guide'},
            headers=headers).json()['fields']['draft_body'] == draft
        assert client.post('/api/content-ideas/brief/draft', json={
            **identity, 'plan_fingerprint': fingerprint,
            'draft_body': 'x' * 20001}, headers=headers).status_code == 422
        changed = client.post('/api/content-ideas/brief/save', json={
            **identity, **fields, 'pillar_mode': 'new', 'pillar_title': 'Freezer planning guide'},
            headers=headers).json()
        assert changed['fields']['draft_body'] == ''
        assert client.post('/api/content-ideas/brief/draft', json={
            **identity, 'plan_fingerprint': fingerprint, 'draft_body': 'Stale'},
            headers=headers).status_code == 409
        assert client.post('/api/content-ideas/brief/save', json={
            **identity, **fields, 'pillar_mode': 'existing', 'pillar_id': 'A01',
            'pillar_title': 'Incompatible title'}, headers=headers).status_code == 422
        existing = client.post('/api/content-ideas/brief/save', json={
            **identity, **fields, 'pillar_mode': 'existing', 'pillar_id': 'A01'},
            headers=headers).json()
        assert existing['fields']['pillar_id'] == 'A01'
