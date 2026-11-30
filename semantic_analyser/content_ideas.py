"""Bounded, evidence-only topic candidates from two user-supplied Google exports.

This deliberately does not estimate ranking difficulty or infer query-to-page
relationships from separate Search Console tables.
"""

import csv
import base64
import binascii
import hashlib
import io
import re
from urllib.parse import urlsplit, urlunsplit
from zipfile import BadZipFile, ZipFile


MAX_ROWS = 5000
STOPWORDS = frozenset('a an and are for from how in is my not of on or the to with your'.split())
RESEARCH_WORDS = frozenset('best buying choose clean compare cost difference fix guide how maintenance repair size temperature tips vs what which why'.split())
INTENT_PREFACE = frozenset('best buying choose compare guide how tips what which why'.split())


class ExportError(ValueError):
    pass


def _table(text, required, *, delimiter=',', skip=0):
    reader = csv.DictReader(io.StringIO(text.lstrip('\ufeff')), delimiter=delimiter)
    if skip:
        reader = csv.DictReader(io.StringIO('\n'.join(text.lstrip('\ufeff').splitlines()[skip:])), delimiter=delimiter)
    if not reader.fieldnames or not set(required) <= set(reader.fieldnames):
        raise ExportError('The uploaded export has missing or incompatible columns.')
    rows = []
    for row in reader:
        if len(rows) >= MAX_ROWS:
            raise ExportError('The export exceeds the 5,000-row review limit.')
        if None in row:
            raise ExportError('The uploaded export has malformed rows.')
        rows.append(row)
    return rows


def _number(value):
    try:
        return max(0, int(str(value).replace(',', '').strip()))
    except (ValueError, TypeError):
        raise ExportError('The uploaded export contains an invalid count.') from None


def _words(value):
    return {word[:-1] if word.endswith('s') and not word.endswith('ss') and len(word) > 4 else word
            for word in re.findall(r'[^\W_]+', value.casefold())
            if len(word) >= 2 and word not in STOPWORDS}


def _research_query(value):
    return bool(set(re.findall(r'[^\W_]+', value.casefold())) & RESEARCH_WORDS)


def _url(value):
    parts = urlsplit(value.strip())
    return urlunsplit((parts.scheme.lower(), parts.netloc.lower(), parts.path.rstrip('/') or '/', '', ''))


def _host(value):
    try:
        host = urlsplit(value.strip()).hostname or ''
    except ValueError:
        return ''
    return host.casefold().removeprefix('www.')


def _topic_groups(candidates):
    """Complete-link word groups for navigation, not validated SEO clusters."""
    terms = [(_words(item['query']) - INTENT_PREFACE) or _words(item['query']) for item in candidates]
    groups = [[index] for index in range(len(candidates))]
    while True:
        best = None
        for left in range(len(groups)):
            for right in range(left + 1, len(groups)):
                pairs = [(terms[a], terms[b]) for a in groups[left] for b in groups[right]]
                if any(len(a & b) < 2 for a, b in pairs):
                    continue
                floor = min(len(a & b) / len(a | b) for a, b in pairs)
                candidate = (floor, -left, -right)
                if floor >= .5 and (best is None or candidate > best[0]):
                    best = (candidate, left, right)
        if best is None:
            break
        _, left, right = best
        groups[left] = sorted(groups[left] + groups[right])
        del groups[right]
    output = []
    for indices in groups:
        queries = [candidates[index]['query'] for index in indices]
        signature = hashlib.sha256('\0'.join(sorted(queries)).encode()).hexdigest()[:16]
        output.append({'id': signature, 'label': queries[0], 'queries': queries})
    return output


def _filtered_page_report(encoded, known_pages):
    if not encoded:
        return None
    try:
        raw = base64.b64decode(encoded, validate=True)
        if len(raw) > 350000:
            raise ExportError('The filtered Search Console ZIP exceeds the 350 KB limit.')
        with ZipFile(io.BytesIO(raw)) as archive:
            entries = archive.infolist()
            names = [item.filename for item in entries]
            if (len(entries) > 8 or len(names) != len(set(names)) or
                    any('/' in name or '\\' in name or item.is_dir() or item.flag_bits & 1
                        for name, item in zip(names, entries)) or
                    not {'Filters.csv', 'Queries.csv', 'Pages.csv'} <= set(names) or
                    sum(item.file_size for item in entries) > 1000000):
                raise ExportError('The filtered Search Console ZIP has unsupported contents.')
            def sheet(name):
                with archive.open(name) as stream:
                    content = stream.read(500001)
                if len(content) > 500000:
                    raise ExportError('A filtered Search Console file exceeds the 500 KB limit.')
                return content.decode('utf-8-sig')
            filters = _table(sheet('Filters.csv'), {'Filter', 'Value'})
            settings = {row['Filter']: row['Value'] for row in filters}
            page_url = settings.get('Page', '').strip()
            if not page_url or _url(page_url) not in known_pages:
                raise ExportError('The filtered report page is not in the uploaded Pages export.')
            page_rows = _table(sheet('Pages.csv'), {'Top pages', 'Clicks', 'Impressions'})
            if len(page_rows) != 1 or _url(page_rows[0]['Top pages']) != _url(page_url):
                raise ExportError('The filtered report page does not match its Page filter.')
            queries = _table(sheet('Queries.csv'), {'Top queries', 'Clicks', 'Impressions', 'Position'})
    except (BadZipFile, binascii.Error, UnicodeDecodeError, RuntimeError, ValueError) as error:
        if isinstance(error, ExportError):
            raise
        raise ExportError('The filtered Search Console ZIP cannot be read safely.') from None
    by_query = {}
    for row in queries:
        query = row['Top queries'].strip().casefold()
        if query:
            by_query[query] = {'url': page_url, 'clicks': _number(row['Clicks']),
                               'impressions': _number(row['Impressions']),
                               'average_position': row['Position'].strip()}
    return {'url': page_url, 'filters': settings, 'query_count': len(queries), 'by_query': by_query}


def suggest_topics(articles, queries_csv, pages_csv, planner_csv, check=lambda: None,
                   page_report_zip_base64=''):
    """Return exploratory candidates from exports; persistence is handled by the API."""
    queries = _table(queries_csv, {'Top queries', 'Clicks', 'Impressions'})
    pages = _table(pages_csv, {'Top pages', 'Clicks', 'Impressions'})
    planner = _table(planner_csv, {'Keyword', 'Avg. monthly searches'}, delimiter='\t', skip=2)
    if not queries or not pages or not planner:
        raise ExportError('Each export must contain data rows.')
    article_hosts = {_host(article.url) for article in articles if article.url}
    if any(urlsplit(row['Top pages'].strip()).scheme.lower() not in {'http', 'https'}
           for row in pages):
        raise ExportError('The Search Console pages contain an unsupported URL.')
    page_hosts = {_host(row['Top pages']) for row in pages}
    if not article_hosts or not page_hosts or '' in page_hosts or not article_hosts & page_hosts:
        raise ExportError('The Search Console pages do not match the current article collection website. Import that website’s articles first.')
    page_report = _filtered_page_report(page_report_zip_base64,
                                        {_url(row['Top pages']) for row in pages})

    planner_terms = {}
    planner_index = {}
    for row in planner:
        check()
        term = row['Keyword'].strip().casefold()
        if term:
            planner_terms[term] = row['Avg. monthly searches'].strip()
            for word in _words(term):
                planner_index.setdefault(word, set()).add(term)

    article_urls = {_url(article.url): article for article in articles if article.url}
    page_evidence = {}
    page_rows = []
    for row in pages:
        check()
        url = _url(row['Top pages'])
        metrics = {'clicks': _number(row['Clicks']), 'impressions': _number(row['Impressions'])}
        page_rows.append({'url': row['Top pages'].strip(), 'words': _words(urlsplit(url).path), **metrics})
        if url in article_urls:
            page_evidence[article_urls[url].id] = metrics

    candidates = []
    for row in queries:
        check()
        query = row['Top queries'].strip()
        if not query or not _research_query(query):
            continue
        terms = _words(query)
        if len(terms) < 2:
            continue
        planner_match = query.casefold() if query.casefold() in planner_terms else None
        if planner_match is None:
            possible = set().union(*(planner_index.get(word, set()) for word in terms))
            core = terms - INTENT_PREFACE or terms
            key_term = min(core, key=lambda word: (len(planner_index.get(word, ())), word))
            scored = []
            for term in possible:
                term_words = _words(term)
                shared = len(terms & term_words)
                overlap = shared / len(terms | term_words)
                if key_term in term_words and shared >= 2 and overlap >= .5:
                    scored.append((overlap, shared, -len(term_words), term))
            if scored:
                planner_match = max(scored)[-1]
        if planner_match is None:
            continue
        related = []
        for article in articles:
            overlap = len(terms & _words(article.title)) / len(terms)
            if overlap >= .6:
                related.append({'id': article.id, 'title': article.title, 'url': article.url,
                                'page_metrics': page_evidence.get(article.id)})
        core = terms - INTENT_PREFACE or terms
        matching_pages = [page for page in page_rows
                          if len(core & page['words']) >= 2 and
                          len(core & page['words']) / len(core) >= .6]
        matching_pages.sort(key=lambda page: (-len(terms & page['words']),
                                             -len(core & page['words']), -page['impressions'], page['url']))
        candidates.append({'query': query, 'clicks': _number(row['Clicks']),
                           'impressions': _number(row['Impressions']),
                           'planner_term': planner_match,
                           'planner_match': 'exact' if planner_match == query.casefold() else 'related wording',
                           'planner_avg_monthly_searches': planner_terms[planner_match],
                           'related_articles': related[:3],
                           'confirmed_query_page': page_report['by_query'].get(query.casefold()) if page_report else None,
                           'matching_page_urls': [{key: page[key] for key in ('url', 'clicks', 'impressions')}
                                                  for page in matching_pages[:5]]})

    candidates.sort(key=lambda item: (-item['impressions'], -item['clicks'], item['query'].casefold()))
    shown = candidates[:20]
    return {'candidates': shown, 'topic_groups': _topic_groups(shown),
            'matched_query_count': len(candidates),
            'query_rows': len(queries), 'page_rows': len(pages), 'planner_rows': len(planner),
            'matched_article_pages': len(page_evidence), 'article_count': len(articles),
            'filtered_page_report': ({'url': page_report['url'], 'query_count': page_report['query_count'],
                                      'filters': page_report['filters']} if page_report else None),
            'matched_hosts': sorted(article_hosts & page_hosts),
            'truncated': len(candidates) > 20,
            'notice': 'Exploratory research-style queries only. Topic groups connect shared wording, not verified intent or pillar relationships. A related Planner term is not the same query. Existing pages are matched by URL words and articles by title words; neither proves the page answers this query or received its traffic. Planner volumes are rounded estimates and Ads competition is not organic SEO difficulty.'}
