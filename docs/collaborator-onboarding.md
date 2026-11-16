# Collaborator onboarding

Semantic Content Analyser helps website owners and SEO editors review how articles in a collection relate. A visitor can import articles, inspect suggested relationships and export reports. The application offers evidence for a person to review; it does not edit the visitor's website.

## What the features mean

- **Semantic search** finds articles whose meaning is close to a question, even when they use different words.
- **Internal-link suggestions** show a possible link from one article to another, alongside the source and destination passages. An editor decides whether the link helps readers.
- **Content-overlap analysis** flags pairs of passages that may cover similar material. A high score does not prove duplication or mean the articles should be merged.
- **PDF reports** export the completed search, link or overlap results with the available evidence and review status.

MiniLM turns passages into numerical embeddings for comparison. It **does not generate text** or write recommendations. The interface presents ranked matches and their original passages; editorial decisions belong to people.

## How it fits together

The browser interface in `web/` calls the FastAPI backend in `semantic_analyser/`. The backend uses one CPU-loaded MiniLM model for meaning-based comparisons and also supports TF-IDF as a keyword baseline. SQLite stores article collections and reviews in isolated temporary visitor workspaces. Docker packages the service, Caddy routes HTTPS traffic, and the live demo runs on AWS Lightsail. The offline evaluation scripts are separate from this request path.

## How results are evaluated

Frozen datasets keep the article examples and previous rankings stable. Existing human decisions are limited and were made after AI screening, so they are **not independent ground truth**. Evaluation code calculates metrics only where eligible labels are complete; editors still inspect mistakes and uncertain recommendations manually. Never infer quality from a cosine score alone.

PR [#2](https://github.com/Chaytou-141/semantic-content-analyser/pull/2) adds an **offline LLM judge**. The intended small pilot uses GPT-4o-mini through the OpenAI Responses API; the model remains configurable with `OPENAI_JUDGE_MODEL`. The judge receives bounded article-text passages and a task-specific rubric, without MiniLM scores, rankings or human labels. Its decisions can then be compared with the existing human labels, without replacing them. It is **not part of the public application**. Implementation and mocked tests pass, and the 20-example dry run passes. **No real API judgement has run yet**; a one-example smoke test and five-example pilot are pending.

## Repository map

| Path | Purpose |
| --- | --- |
| `semantic_analyser/`, `web/` | Backend and browser interface |
| `tests/` | Automated tests, including mocked judge API tests |
| `Dockerfile`, `deploy/` | Container, proxy and deployment configuration |
| `evaluations/phase3*/` | Frozen rankings, labels and review material |
| `scripts/llm_judge.py`, `evaluations/llm-judge/` | Offline judge and its methodology |
| `docs/` | Architecture, verification and development notes |

## Local setup and collaboration

Use Python 3.12 from the repository root. On Windows, the safe starting commands are:

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe -m pytest -q
```

See the [README](../README.md#run-locally-on-windows) for local server commands, [architecture](architecture.md) for the application flow and the [judge methodology](../evaluations/llm-judge/README.md) before running an evaluation. Tests use fixtures and mocked API responses; they must not contact the real API.

Create a feature branch, make a focused change, commit it and open or update a pull request. Wait for CI and a review before merging into `main`. Do not deploy or change AWS resources without approval.

Never commit API keys, `.env` files, visitor data or private JSONL judge outputs. Keep them out of pull requests. Do not modify frozen evaluation artefacts without regenerating and verifying their fingerprints through the repository's deterministic process.

## Suggested first review

Start with [PR #2](https://github.com/Chaytou-141/semantic-content-analyser/pull/2) and inspect:

1. Whether each rubric asks the right editorial question.
2. Whether prompts hide model scores, rankings and previous decisions.
3. Whether retries, confirmation and request budgets prevent accidental API use.
4. Whether raw outputs and keys stay private and the mocked tests work in CI.
5. Whether the Phase 3G registry still matches its frozen source files.
