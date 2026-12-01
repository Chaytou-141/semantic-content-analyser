"""Offline desktop/mobile checks for the cluster map and editorial pillar action."""

import mimetypes
import os
from pathlib import Path
from urllib.parse import urlsplit

import pytest
from playwright.sync_api import expect, sync_playwright


ROOT = Path(__file__).resolve().parents[1]
ARTICLES = [
    {'id': aid, 'title': title, 'body': 'A short authorised example article.', 'topic': '',
     'url': f'https://example.com/{aid.lower()}', 'eligible': True, 'existing_links': []}
    for aid, title in [('A', 'Choosing a cafe display fridge'), ('B', 'Sizing a refrigerated display'),
                       ('C', 'Cleaning an espresso grinder')]
]


@pytest.mark.parametrize('width', [1280, 390])
def test_cluster_map_is_readable_and_pillar_needs_editor_confirmation(width):
    saved = []
    excluded = []
    errors = []
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        page = browser.new_page(viewport={'width': width, 'height': 900})
        page.on('pageerror', lambda error: errors.append(str(error)))

        def route(request):
            path = urlsplit(request.request.url).path
            if path == '/api/session':
                request.fulfill(json={'authenticated': True, 'password_required': False})
            elif path == '/api/articles':
                request.fulfill(json={'articles': ARTICLES, 'collection_revision': 'fixture-revision'})
            elif path == '/api/meta':
                request.fulfill(json={'website_fetch_enabled': False, 'workspace_mode': 'local'})
            elif path == '/api/content-ideas/saved':
                request.fulfill(json={'saved': False, 'collection_revision': 'fixture-revision'})
            elif path == '/api/clusters':
                request.fulfill(json={'article_count': 3, 'collection_revision': 'fixture-revision',
                                      'threshold': .6, 'method': 'embeddings',
                                      'excluded_pairs': [{'first_id': 'A', 'second_id': 'B'}] if excluded else [],
                                      'groups': ([] if excluded else [
                    {'id': 'a' * 16, 'members': [{'id': item['id'], 'title': item['title'], 'url': item['url']}
                                               for item in ARTICLES[:2]], 'representative_id': 'A',
                     'pillar_id': saved[-1] if saved else None,
                     'edges': [{'target_id': 'B', 'score': .73, 'source_passage': 'Cafe display needs shelves.',
                                'source_start': 0, 'source_end': 26,
                                'target_passage': 'Size the refrigerated display.', 'target_start': 0, 'target_end': 30}]}]) +
                                      [{'id': item['id'] * 16, 'members': [{'id': item['id'], 'title': item['title'],
                                                                           'url': item['url']}],
                                        'representative_id': item['id'], 'pillar_id': None, 'edges': []}
                                       for item in (ARTICLES if excluded else ARTICLES[2:])]})
            elif path == '/api/clusters/pillar':
                assert request.request.headers['if-match'] == 'fixture-revision'
                saved.append(request.request.post_data_json['pillar_id'])
                request.fulfill(json={'group_id': 'a' * 16, 'pillar_id': saved[-1],
                                      'collection_revision': 'fixture-revision'})
            elif path == '/api/clusters/review':
                assert request.request.headers['if-match'] == 'fixture-revision'
                excluded[:] = [True] if request.request.post_data_json['excluded'] else []
                request.fulfill(json={'saved': True, 'collection_revision': 'fixture-revision'})
            else:
                asset = ROOT / 'web' / ('index.html' if path == '/' else path.removeprefix('/static/'))
                assert asset.is_file() and asset.resolve().is_relative_to((ROOT / 'web').resolve())
                request.fulfill(body=asset.read_bytes(), content_type=mimetypes.guess_type(asset)[0] or 'application/octet-stream')

        page.route('**/*', route)
        page.goto('http://offline.test/#clusters')
        expect(page.locator('#view-clusters')).to_be_visible()
        assert 'Instrument Sans' in page.locator('#view-clusters').evaluate('(node) => getComputedStyle(node).fontFamily')
        assert page.locator('#view-clusters').evaluate('(node) => getComputedStyle(node).color') == 'rgb(45, 36, 53)'
        assert page.locator('#view-clusters').evaluate('(node) => getComputedStyle(node).fontWeight') == '500'
        active = page.locator('#analysis-nav .nav-item.active').bounding_box()
        assert active['x'] >= 0 and active['x'] + active['width'] <= width
        page.locator('#clusters-form button').click()
        expect(page.locator('.cluster-card')).to_have_count(1)
        expect(page.locator('.cluster-plot-point')).to_have_count(3)
        expect(page.locator('.cluster-plot-heading h2')).to_have_text('Article relationship map')
        assert 'not a similarity score' in page.locator('.cluster-plot').inner_text()
        expect(page.locator('.cluster-plot-key')).to_contain_text('Outline = articles meeting your match setting')
        initial_view = page.locator('.cluster-plot-svg').get_attribute('viewBox')
        page.get_by_role('button', name='Zoom in to article plot').click()
        assert page.locator('.cluster-plot-svg').get_attribute('viewBox') != initial_view
        page.get_by_role('button', name='Reset view').click()
        assert page.locator('.cluster-plot-svg').get_attribute('viewBox') == initial_view
        point = page.locator('.cluster-plot-point[data-article-id="B"]')
        point.hover()
        expect(page.locator('.cluster-plot-preview')).to_contain_text('Sizing a refrigerated display')
        expect(page.locator('.cluster-plot-preview')).to_contain_text('Cafe display needs shelves.')
        expect(page.locator('.cluster-plot-preview')).to_contain_text('whole-article similarity')
        expect(page.locator('.cluster-card.plot-target-card')).to_have_count(0)
        point.focus()
        page.keyboard.press('Enter')
        expect(page.locator('.cluster-plot-preview')).to_contain_text('Sizing a refrigerated display')
        page.locator('.cluster-plot-preview .plot-preview-action').click()
        expect(page.locator('.cluster-card.plot-target-card')).to_have_count(1)
        assert point.get_attribute('aria-label').startswith('Sizing a refrigerated display')
        expect(page.locator('.cluster-spoke')).to_have_count(1)
        expect(page.locator('.cluster-evidence')).to_contain_text('Cafe display needs shelves.')
        expect(page.locator('.cluster-evidence')).to_contain_text('Size the refrigerated display.')
        expect(page.locator('.cluster-singletons')).to_contain_text('1 article without a close match')
        page.locator('.cluster-plot-point[data-article-id="C"]').click()
        expect(page.locator('.cluster-plot-preview')).to_contain_text('Cleaning an espresso grinder')
        page.locator('.cluster-plot-preview .plot-preview-action').click()
        assert page.locator('.cluster-singletons').get_attribute('open') is not None
        assert not page.locator('#clusters-results').inner_text().rstrip().endswith('null')
        if os.getenv('CLUSTER_SCREENSHOTS'):
            output = ROOT / 'runtime' / 'cluster-preview'
            output.mkdir(parents=True, exist_ok=True)
            page.screenshot(path=str(output / f'cluster-{width}.png'), full_page=True)
        assert saved == []
        page.locator('.cluster-pillar-form select').select_option('B')
        page.locator('.cluster-pillar-form button').click()
        expect(page.locator('.cluster-hub')).to_contain_text('Main article you chose: Sizing a refrigerated display')
        assert saved == ['B']
        page.locator('.cluster-correction').click()
        expect(page.locator('.cluster-card')).to_have_count(0)
        expect(page.locator('.cluster-corrections')).to_contain_text('Choosing a cafe display fridge')
        page.locator('.cluster-corrections button').click()
        expect(page.locator('.cluster-card')).to_have_count(1)
        assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
        page.evaluate('invalidateResults()')
        expect(page.locator('#clusters-results')).to_contain_text('Map articles again')
        assert not errors
        browser.close()
