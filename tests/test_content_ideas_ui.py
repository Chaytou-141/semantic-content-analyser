"""Offline browser check for saved reports and interactive topic choices."""

import mimetypes
import os
from pathlib import Path
from urllib.parse import urlsplit

import pytest
from playwright.sync_api import expect, sync_playwright


ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize('width', [1280, 390])
def test_content_ideas_upload_graph_decision_and_resume(width):
    errors = []
    received = []
    saved = {}
    saved_brief = {}
    sample = {'collection_revision': 'current', 'dataset_hash': 'a' * 64,
              'matched_query_count': 2, 'matched_article_pages': 0,
              'saved': True, 'filenames': {'queries': 'Queries.csv', 'pages': 'Pages.csv',
                                          'planner': 'Keyword Stats.csv'},
              'notice': 'Review intent before writing.',
              'topic_groups': [{'id': 'b' * 16, 'label': 'bar fridge size',
                                'queries': ['bar fridge size', 'best bar fridge']}],
              'candidates': [
                  {'query': query, 'impressions': impressions, 'clicks': 2,
                   'planner_term': query, 'planner_match': 'exact',
                   'planner_avg_monthly_searches': '500', 'related_articles': [],
                   'matching_page_urls': [{'url': 'https://example.com/bar-fridge-size/',
                                           'clicks': 2, 'impressions': 88}]}
                  for query, impressions in [('bar fridge size', 134), ('best bar fridge', 75)]]}
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        page = browser.new_page(viewport={'width': width, 'height': 800})
        page.on('pageerror', lambda error: errors.append(str(error)))

        def route(request):
            path = urlsplit(request.request.url).path
            if path == '/api/session':
                request.fulfill(json={'authenticated': True, 'password_required': False})
            elif path == '/api/articles':
                request.fulfill(json={'articles': [], 'collection_revision': 'current'})
            elif path == '/api/meta':
                request.fulfill(json={'website_fetch_enabled': False, 'workspace_mode': 'local'})
            elif path == '/api/content-ideas/saved':
                request.fulfill(json=saved or {'saved': False, 'collection_revision': 'current'})
            elif path == '/api/content-ideas/save':
                received.append(request.request.post_data_json)
                assert request.request.headers['if-match'] == 'current'
                saved.update(sample, decisions={})
                request.fulfill(json=saved)
            elif path == '/api/content-ideas/decision':
                decision = request.request.post_data_json
                assert request.request.headers['if-match'] == 'current'
                saved['decisions'][decision['query']] = {key: decision[key] for key in ('decision', 'chosen', 'note')}
                request.fulfill(json={**decision, 'saved': True, 'collection_revision': 'current'})
            elif path == '/api/content-ideas/page-review':
                request.fulfill(json={'collection_revision': 'current', 'article_count': 2, 'pages': [
                    {'url': 'https://example.com/bar-fridge-size/', 'status': 'matched'},
                    {'url': 'https://example.com/other', 'status': 'not_imported'}],
                    'collection_matches': [{'title': 'Fridge sizes', 'url': 'https://example.com/bar-fridge-size/',
                                            'score': 0.75, 'passage': 'Choose the right fridge size.'}]})
            elif path in {'/api/content-ideas/brief', '/api/content-ideas/brief/save',
                          '/api/content-ideas/brief/draft'}:
                submitted = request.request.post_data_json
                assert submitted['query'] == 'best bar fridge'
                fields = {'focus_keyword': 'best bar fridge', 'seo_title': 'best bar fridge',
                          'slug': '', 'meta_description': '', 'existing_url': '', 'outline_notes': '',
                          'pillar_mode': 'undecided', 'pillar_id': '', 'pillar_title': '',
                          'draft_body': ''}
                fields.update(saved_brief)
                if path.endswith('/save'):
                    fields.update({key: submitted[key] for key in fields if key in submitted})
                    saved_brief.update(fields)
                elif path.endswith('/draft'):
                    assert submitted['plan_fingerprint'] == 'b' * 24
                    fields['draft_body'] = submitted['draft_body']
                    saved_brief.update(fields)
                request.fulfill(json={'query': 'best bar fridge', 'action': 'refresh', 'site': 'example.com',
                    'fields': fields, 'query_evidence': {'clicks': 2, 'impressions': 75},
                    'planner_evidence': {'term': 'best bar fridge', 'match': 'exact',
                                         'avg_monthly_searches': '500'},
                    'confirmed_query_page': None, 'possible_pages': [], 'related_articles': [],
                    'pillar_candidates': [{'id': 'A1', 'title': 'Bar fridge guide',
                                           'url': 'https://example.com/bar-fridge-guide'}],
                    'notice': 'Inspect the existing site.', 'dataset_hash': 'a' * 64,
                    'collection_revision': 'current', 'plan_fingerprint': 'b' * 24,
                    'draft_body': fields['draft_body'],
                    'saved': bool(saved_brief)})
            else:
                asset = ROOT / 'web' / ('index.html' if path == '/' else path.removeprefix('/static/'))
                assert asset.is_file() and asset.resolve().is_relative_to((ROOT / 'web').resolve())
                request.fulfill(body=asset.read_bytes(), content_type=mimetypes.guess_type(asset)[0] or 'application/octet-stream')

        page.route('**/*', route)
        page.goto('http://offline.test/#clusters')
        page.get_by_role('link', name='Content writing').click()
        expect(page.locator('#view-writing')).to_be_visible()
        expect(page.locator('#view-writing')).to_contain_text('does not generate or publish')
        page.get_by_role('link', name='Go to content planning').click()
        expect(page.locator('#view-clusters')).to_be_visible()
        planner = ('Keyword Stats\n1 November 2025 - 31 October 2026\n'
                   'Keyword\tAvg. monthly searches\nbar fridge size\t500\nbest bar fridge\t500\n')
        page.locator('#ideas-queries').set_input_files({'name': 'Queries.csv', 'mimeType': 'text/csv',
            'buffer': b'Top queries,Clicks,Impressions\nbar fridge size,2,134\nbest bar fridge,2,75\n'})
        page.locator('#ideas-pages').set_input_files({'name': 'Pages.csv', 'mimeType': 'text/csv',
            'buffer': b'Top pages,Clicks,Impressions\nhttps://example.com/page,2,134\n'})
        page.locator('#ideas-planner').set_input_files({'name': 'Keyword Stats.csv', 'mimeType': 'text/csv',
            'buffer': b'\xff\xfe' + planner.encode('utf-16le')})
        page.locator('#ideas-form button').click()
        expect(page.locator('.idea-card')).to_have_count(1)
        expect(page.locator('.topic-shortlist-item')).to_have_count(2)
        assert page.locator('.topic-shortlist-item span').first.evaluate('(node) => getComputedStyle(node).fontSize') == '14px'
        assert page.locator('.topic-shortlist-item span').first.evaluate('(node) => getComputedStyle(node).color') == 'rgb(62, 52, 71)'
        expect(page.locator('.planning-steps li.current')).to_contain_text('Choose a topic')
        expect(page.locator('.topic-node')).to_have_count(2)
        expect(page.locator('.topic-plot .cluster-plot-point')).to_have_count(2)
        page.locator('.topic-map-disclosure > summary').click()
        expect(page.locator('.topic-plot .cluster-plot-heading h2')).to_have_text('Search topic map')
        assert 'similar words' in page.locator('.topic-plot').inner_text()
        expect(page.locator('.topic-plot .cluster-plot-key')).to_contain_text('Outline = phrases sharing words')
        if width == 390:
            frame = page.locator('.topic-plot .cluster-plot-frame').bounding_box()
            point_bounds = page.locator('.topic-plot .cluster-plot-point').first.bounding_box()
            assert point_bounds['x'] + point_bounds['width'] > frame['x']
            assert point_bounds['x'] < frame['x'] + frame['width']
            assert point_bounds['x'] > frame['x'] + 20
            assert point_bounds['x'] < frame['x'] + frame['width'] - 20
        if os.getenv('TOPIC_SCREENSHOTS'):
            output = ROOT / 'runtime' / 'cluster-preview'
            output.mkdir(parents=True, exist_ok=True)
            page.screenshot(path=str(output / f'topic-{width}.png'), full_page=True)
        expect(page.locator('.idea-card')).to_contain_text('bar fridge size')
        expect(page.locator('.idea-card')).to_contain_text('example.com/bar-fridge-size')
        page.get_by_role('button', name='Find related articles in my collection').click()
        expect(page.locator('.page-review')).to_contain_text('Choose the right fridge size.')
        expect(page.locator('.page-review')).to_contain_text('1 website page needs checking')
        expect(page.locator('.page-review-unchecked a')).to_have_attribute('href', 'https://example.com/other')
        expect(page.locator('.idea-card')).not_to_contain_text('No title-word match')
        assert received[0]['planner_csv'].startswith('Keyword Stats')
        topic_point = page.locator('.topic-plot .cluster-plot-point[data-article-id="best bar fridge"]')
        topic_point.hover()
        expect(page.locator('.topic-plot .cluster-plot-preview')).to_contain_text('best bar fridge')
        expect(page.locator('.topic-plot .cluster-plot-preview')).to_contain_text('75 times')
        expect(page.locator('.idea-card h3')).to_have_text('bar fridge size')
        topic_point.click()
        page.locator('.topic-plot .plot-preview-action').click()
        expect(page.locator('.idea-card h3')).to_have_text('best bar fridge')
        page.get_by_role('button', name='This page answers the question').click()
        expect(page.locator('.topic-decision-form select')).to_have_value('refresh')
        expect(page.locator('.topic-decision-form textarea')).to_have_value('I reviewed this page and it answers the question: https://example.com/bar-fridge-size/')
        page.locator('.topic-decision-form textarea').fill('Read the existing guide first.')
        page.locator('.topic-decision-form button').click()
        expect(page.locator('.idea-card-heading .topic-chosen')).to_have_text('Selected for brief')
        expect(page.locator('.content-brief h3')).to_contain_text('best bar fridge')
        expect(page.locator('.content-brief')).to_contain_text('75 impressions')
        page.wait_for_function("""() => {
            const top = document.querySelector('.content-brief-area').getBoundingClientRect().top;
            const expected = innerWidth <= 700 ? 124 : 96;
            return Math.abs(top - expected) <= 12;
        }""")
        assert page.locator('.planning-steps').bounding_box()['y'] <= 2
        page.locator('.content-brief input[name=existing_url]').fill('https://example.com/bar-fridge-size/')
        page.locator('.content-brief textarea[name=outline_notes]').fill('Check the current page first.')
        page.locator('.content-brief select[name=pillar_mode]').select_option('existing' if width == 1280 else 'new')
        if width == 1280:
            page.locator('.content-brief select[name=pillar_id]').select_option('A1')
        else:
            page.locator('.content-brief input[name=pillar_title]').fill('Bar fridge guide')
        page.locator('.content-brief-form button').click()
        expect(page.locator('.content-brief')).to_contain_text('Saved plan')
        expect(page.locator('.content-brief textarea[name=outline_notes]')).to_have_value('Check the current page first.')
        expect(page.locator('.writing-workspace')).to_be_visible()
        page.locator('.content-draft-form textarea').fill('A practical guide to bar fridges.\n\n<script>alert(1)</script> is plain draft text.')
        expect(page.locator('.draft-status')).to_have_text('Unsaved changes')
        expect(page.locator('.draft-actions button').last).to_be_disabled()
        page.locator('.content-draft-form button[type=submit]').click()
        expect(page.locator('.draft-status')).to_have_text('Saved draft')
        with page.expect_download() as exported:
            page.locator('.draft-actions button').last.click()
        html = Path(exported.value.path()).read_text(encoding='utf-8')
        assert '&lt;script&gt;' in html and '<script>' not in html
        if os.getenv('TOPIC_SCREENSHOTS'):
            page.screenshot(path=str(output / f'brief-{width}.png'), full_page=True)
        page.reload()
        expect(page.locator('.topic-node')).to_have_count(2)
        page.locator('.topic-shortlist-item').filter(has_text='best bar fridge').click()
        page.wait_for_function("""() => {
            const top = document.querySelector('.topic-detail').getBoundingClientRect().top;
            const expected = innerWidth <= 700 ? 124 : 96;
            return Math.abs(top - expected) <= 12;
        }""")
        steps = page.locator('.planning-steps')
        assert steps.bounding_box()['y'] <= 2
        assert steps.evaluate('(node) => getComputedStyle(node).backgroundColor') == 'rgb(233, 225, 237)'
        assert steps.locator('li.current').evaluate('(node) => getComputedStyle(node).backgroundColor') == 'rgb(255, 255, 255)'
        expect(steps.locator('li.current')).to_contain_text('Set page and pillar')
        if os.getenv('TOPIC_SCREENSHOTS'):
            page.screenshot(path=str(output / f'steps-{width}.png'))
        expect(page.locator('.topic-decision-form select')).to_have_value('refresh')
        expect(page.locator('.topic-decision-form textarea')).to_have_value('Read the existing guide first.')
        page.locator('.idea-card > button').click()
        assert page.locator('.content-draft-form textarea').input_value().startswith('A practical guide')
        assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
        assert not errors
        browser.close()
