"""Reviewable content-brief starters from already saved search evidence."""

import re
import hashlib
import json
from urllib.parse import urlsplit

from .content_ideas import _table, _url


def brief_for(candidate, decision, pages_csv, site, saved_fields=None, articles=()):
    """Keep observed evidence separate from editable, unverified draft wording."""
    query = candidate['query']
    def on_site(url):
        return (urlsplit(url).hostname or '').casefold().removeprefix('www.') == site

    pages = [row['Top pages'].strip() for row in _table(
        pages_csv, {'Top pages', 'Clicks', 'Impressions'})
        if on_site(row['Top pages'].strip())]
    slug = '-'.join(re.findall(r'[a-z0-9]+', query.casefold()))[:120].strip('-')
    defaults = {
        'focus_keyword': query,
        'seo_title': query[:120],
        'slug': slug if decision == 'new' else '',
        'meta_description': (f"Explore {query[:80].rstrip(' .')}. Review the key questions "
                             'and decide what information you need next.'),
        'existing_url': candidate['confirmed_query_page']['url'] if
            decision == 'refresh' and candidate['confirmed_query_page'] and
            on_site(candidate['confirmed_query_page']['url']) else '',
        'outline_notes': '',
        'pillar_mode': 'undecided',
        'pillar_id': '',
        'pillar_title': '',
        'draft_body': '',
    }
    fields = {**defaults, **(saved_fields or {})}
    related_ids = {article['id'] for article in candidate['related_articles']}
    pillar_articles = sorted((article for article in articles if on_site(article.url)),
                             key=lambda article: (article.id not in related_ids, article.title.casefold()))
    return {
        'query': query, 'action': decision, 'site': site, 'fields': fields,
        'query_evidence': {'clicks': candidate['clicks'], 'impressions': candidate['impressions']},
        'planner_evidence': {'term': candidate['planner_term'], 'match': candidate['planner_match'],
                             'avg_monthly_searches': candidate['planner_avg_monthly_searches']},
        'confirmed_query_page': candidate['confirmed_query_page'] if
            candidate['confirmed_query_page'] and on_site(candidate['confirmed_query_page']['url']) else None,
        'possible_pages': [page for page in candidate['matching_page_urls'] if on_site(page['url'])],
        'related_articles': candidate['related_articles'],
        'pillar_candidates': [{'id': article.id, 'title': article.title, 'url': article.url,
                               'title_word_match': article.id in related_ids}
                              for article in pillar_articles],
        'available_page_urls': pages,
        'notice': ('Draft fields are editorial starting points, not generated article text or an SEO forecast. '
                   'Pages matched by URL words and articles matched by title words need manual inspection. '
                   'A new-page decision does not prove a content gap; check the existing site first.'),
    }


def valid_existing_url(value, pages):
    return not value or _url(value) in {_url(page) for page in pages}


def plan_fingerprint(fields):
    """Tie a draft save to the content plan the editor actually saw."""
    keys = ('focus_keyword', 'seo_title', 'slug', 'meta_description', 'existing_url',
            'outline_notes', 'pillar_mode', 'pillar_id', 'pillar_title')
    payload = {key: fields.get(key, '') for key in keys}
    return hashlib.sha256(json.dumps(payload, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:24]
