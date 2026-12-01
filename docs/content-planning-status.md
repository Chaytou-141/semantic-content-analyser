# Content planning and writing: development status

Local development record, 1 December 2026. This is a prototype for editorial
review, not an automatic SEO or article-generation system.

## Implemented

- Import Search Console query and page CSVs and a Keyword Planner CSV into the
  current temporary workspace. An optional page-filtered report provides
  query-to-page evidence where available.
- Suggest research-style topics and display search data with its limitations.
  Word matches and search impressions do not predict rankings or traffic.
- Review URL-matched pages, find semantically related passages across the
  imported collection, and record an editorial decision. Similarity does not
  establish that a page answers a query. Pages outside the collection are not
  analysed; fetching or adding one page separately is not implemented.
- Save a topic decision and an editable page and pillar plan, write a manual
  draft, and export it as HTML. No text generation or publishing is provided.
- Provide content planning and writing navigation, accessible controls and
  desktop/mobile layouts. Saved reports and choices are tied to the collection
  revision and temporary workspace lifetime.

## Verification

On 1 December 2026, `python -m pytest tests/test_content_ideas.py
tests/test_content_ideas_ui.py tests/test_cluster_ui.py -q` passed: 18 tests.
Browser tests use offline fixtures at desktop and mobile widths; model tests use
a deterministic fake model. This does not measure real model quality or validate
SEO recommendations. Previous evaluation and benchmark evidence is unchanged.

## Next testing and development

- Independently review topic choices, passage relevance and decisions against
  full page content, including pages missing from the imported collection.
- Validate preservation, isolation and expiry of saved reports and drafts under
  realistic visitor and restart scenarios before a public release.
- Assess larger collections against fetch, character, passage, memory and time
  budgets before changing limits. The current import replaces the collection.
- Consider safe single-page import and evidence-grounded summaries; test their
  quality and security before using them for editorial recommendations.
- Run the complete test suite and deployment checks before release. No public
  deployment or automatic publishing is included in this work.
