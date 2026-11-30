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
            else:
                asset = ROOT / 'web' / ('index.html' if path == '/' else path.removeprefix('/static/'))
                assert asset.is_file() and asset.resolve().is_relative_to((ROOT / 'web').resolve())
                request.fulfill(body=asset.read_bytes(), content_type=mimetypes.guess_type(asset)[0] or 'application/octet-stream')

        page.route('**/*', route)
        page.goto('http://offline.test/#clusters')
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
        expect(page.locator('.topic-node')).to_have_count(2)
        expect(page.locator('.topic-plot .cluster-plot-point')).to_have_count(2)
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
        assert received[0]['planner_csv'].startswith('Keyword Stats')
        topic_point = page.locator('.topic-plot .cluster-plot-point[data-article-id="best bar fridge"]')
        topic_point.hover()
        expect(page.locator('.topic-plot .cluster-plot-preview')).to_contain_text('best bar fridge')
        expect(page.locator('.topic-plot .cluster-plot-preview')).to_contain_text('75 times')
        expect(page.locator('.idea-card h3')).to_have_text('bar fridge size')
        topic_point.click()
        page.locator('.topic-plot .plot-preview-action').click()
        expect(page.locator('.idea-card h3')).to_have_text('best bar fridge')
        page.locator('.topic-decision-form select').select_option('refresh')
        page.locator('.topic-decision-form input[type=checkbox]').check()
        page.locator('.topic-decision-form textarea').fill('Read the existing guide first.')
        page.locator('.topic-decision-form button').click()
        expect(page.locator('.topic-chosen')).to_have_text('Selected for brief')
        page.reload()
        expect(page.locator('.topic-node')).to_have_count(2)
        page.locator('.topic-list summary').click()
        page.locator('.topic-node').filter(has_text='best bar fridge').click()
        expect(page.locator('.topic-decision-form select')).to_have_value('refresh')
        assert page.locator('.topic-decision-form input[type=checkbox]').is_checked()
        expect(page.locator('.topic-decision-form textarea')).to_have_value('Read the existing guide first.')
        assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
        assert not errors
        browser.close()
