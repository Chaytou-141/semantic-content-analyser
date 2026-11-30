"""Topic grouping is an editorial map, not a change to recommendation ranking."""

import numpy as np
from fastapi.testclient import TestClient

from semantic_analyser.api import create_app
from semantic_analyser.clusters import cluster_map
from semantic_analyser.config import Settings
from semantic_analyser.schemas import Article


def test_complete_link_groups_only_mutually_close_articles():
    articles = [Article(id=aid, title=aid, body='text') for aid in 'ABC']
    chunks = [{'article_id': aid, 'text': aid, 'start': 0, 'end': 1} for aid in 'ABC']
    # A--B and B--C pass 0.6, but A--C does not; chaining must not join all three.
    vectors = np.asarray([[1, 0], [.8, .6], [.28, .96]])
    groups = cluster_map(articles, chunks, vectors, .6)
    assert sorted(len(group['members']) for group in groups) == [1, 2]
    assert all(group['pillar_id'] is None for group in groups)
    pair = next(group for group in groups if len(group['members']) == 2)
    assert len(pair['edges']) == 1
    assert pair['edges'][0]['source_passage'] in 'ABC'


def test_pillar_choice_is_owned_and_cleared_on_collection_change(tmp_path, engine):
    settings = Settings(database_path=tmp_path / 'local.sqlite3', workspace_mode='visitor',
                        visitor_root=tmp_path / 'visitors', password='', secret='test-secret-' * 4)
    app = create_app(settings, engine)
    with TestClient(app, headers={'X-Workspace-Request': 'true'}) as client:
        a_session = client.get('/api/session')
        a_cookie = a_session.cookies.get('semantic_visitor')
        b_session = client.get('/api/session', headers={'Cookie': ''})
        b_cookie = b_session.cookies.get('semantic_visitor')
        assert a_cookie != b_cookie

        def request(cookie, method, path, revision=None, data=None):
            headers = {'Cookie': f'semantic_visitor={cookie}'}
            if revision:
                headers['If-Match'] = revision
            return client.request(method, path, headers=headers, json=data)

        a_revision = request(a_cookie, 'GET', '/api/articles').json()['collection_revision']
        b_revision = request(b_cookie, 'GET', '/api/articles').json()['collection_revision']
        csv = 'id,title,body\nA,Freezer guide,freezer baskets dividers storage layout\nB,Freezer guide,freezer baskets dividers storage layout\nC,Coffee guide,espresso beans grinder brewing method'
        a_import = request(a_cookie, 'POST', '/api/articles/import', a_revision, {'csv_text': csv})
        b_import = request(b_cookie, 'POST', '/api/articles/import', b_revision, {'csv_text': csv})
        assert a_import.status_code == b_import.status_code == 200
        a_revision = a_import.json()['collection_revision']
        b_revision = b_import.json()['collection_revision']
        a_map = request(a_cookie, 'POST', '/api/clusters', a_revision, {'threshold': .8}).json()
        group = next(group for group in a_map['groups'] if len(group['members']) == 2)
        assert {member['id'] for member in group['members']} == {'A', 'B'}
        assert group['pillar_id'] is None
        choice = {'group_id': group['id'], 'pillar_id': 'B', 'threshold': .8}
        assert request(a_cookie, 'POST', '/api/clusters/pillar', a_revision, choice).status_code == 200
        assert next(g for g in request(a_cookie, 'POST', '/api/clusters', a_revision, {'threshold': .8}).json()['groups']
                    if g['id'] == group['id'])['pillar_id'] == 'B'
        assert next(g for g in request(b_cookie, 'POST', '/api/clusters', b_revision, {'threshold': .8}).json()['groups']
                    if g['id'] == group['id'])['pillar_id'] is None
        assert request(a_cookie, 'POST', '/api/clusters/pillar', a_revision,
                       {**choice, 'pillar_id': 'C'}).status_code == 422
        assert request(a_cookie, 'POST', '/api/clusters/pillar', b_revision, choice).status_code == 409
        correction = {'first_id': 'A', 'second_id': 'B', 'threshold': .8, 'excluded': True}
        assert request(a_cookie, 'POST', '/api/clusters/review', a_revision, correction).status_code == 200
        corrected = request(a_cookie, 'POST', '/api/clusters', a_revision, {'threshold': .8}).json()
        assert sorted(len(g['members']) for g in corrected['groups']) == [1, 1, 1]
        assert corrected['excluded_pairs'] == [{'first_id': 'A', 'second_id': 'B'}]
        assert request(b_cookie, 'POST', '/api/clusters', b_revision, {'threshold': .8}).json()['excluded_pairs'] == []
        assert request(a_cookie, 'POST', '/api/clusters/review', a_revision,
                       {**correction, 'excluded': False}).status_code == 200
        assert any({item['id'] for item in g['members']} == {'A', 'B'} for g in
                   request(a_cookie, 'POST', '/api/clusters', a_revision, {'threshold': .8}).json()['groups'])
        assert request(a_cookie, 'POST', '/api/articles/reset', a_revision, {}).status_code == 200
        assert request(a_cookie, 'POST', '/api/clusters/pillar', a_revision, choice).status_code == 409
        a_id = app.state.workspaces.signer.loads(a_cookie)['id']
        with app.state.workspaces.entries[a_id].store.connect() as db:
            assert db.execute('SELECT count(*) FROM cluster_pillars').fetchone()[0] == 0
            assert db.execute('SELECT count(*) FROM cluster_exclusions').fetchone()[0] == 0


def test_clustering_does_not_change_link_or_overlap_results(client):
    revision = client.get('/api/articles').json()['collection_revision']
    links_before = client.post('/api/links', json={'source_id': 'A01', 'method': 'embeddings'}).json()
    overlap_before = client.post('/api/overlaps', json={'method': 'embeddings', 'threshold': .65}).json()
    response = client.post('/api/clusters', headers={'If-Match': revision}, json={'threshold': .6})
    assert response.status_code == 200
    assert response.json()['article_count'] == 21
    assert client.post('/api/links', json={'source_id': 'A01', 'method': 'embeddings'}).json() == links_before
    assert client.post('/api/overlaps', json={'method': 'embeddings', 'threshold': .65}).json() == overlap_before
