import csv
import io
import json
import sqlite3
import secrets
from contextlib import contextmanager
from pathlib import Path

from .config import ROOT
from .schemas import Article

MAX_ARTICLES = 100
MAX_TOTAL_CHARACTERS = 250000


def validate_collection(articles):
    if not 1 <= len(articles) <= MAX_ARTICLES:
        raise ValueError(f"A collection must contain between 1 and {MAX_ARTICLES} articles.")
    ids = [a.id for a in articles]
    if len(set(ids)) != len(ids):
        raise ValueError("Article IDs must be unique. No changes were saved.")
    if sum(len(a.title) + len(a.body) for a in articles) > MAX_TOTAL_CHARACTERS:
        raise ValueError("The collection exceeds the 250,000-character limit.")
    unknown = {link for a in articles for link in a.existing_links} - set(ids)
    if unknown:
        raise ValueError("Existing links reference unknown article IDs: " + ", ".join(sorted(unknown)))
    return articles


def parse_csv(text):
    reader = csv.DictReader(io.StringIO(text.lstrip("\ufeff")))
    if not reader.fieldnames or not {"id", "title", "body"} <= set(reader.fieldnames):
        raise ValueError("CSV requires id, title and body columns. Optional: topic, url, eligible, existing_links.")
    allowed = {"id", "title", "body", "topic", "url", "eligible", "existing_links"}
    if len(reader.fieldnames) != len(set(reader.fieldnames)) or set(reader.fieldnames) - allowed:
        raise ValueError("CSV has duplicate or unsupported columns.")
    articles = []
    for number, row in enumerate(reader, start=2):
        if len(articles) >= MAX_ARTICLES:
            raise ValueError(f"CSV exceeds the {MAX_ARTICLES}-article limit.")
        if None in row or any(value is None for value in row.values()):
            raise ValueError(f"CSV row {number} has an unexpected number of fields.")
        flag = row.get("eligible", "true").strip().lower() or "true"
        if flag not in {"true", "false", "1", "0", "yes", "no"}:
            raise ValueError(f"CSV row {number}: eligible must be true or false.")
        row["eligible"] = flag in {"true", "1", "yes"}
        row["existing_links"] = [part.strip() for part in row.get("existing_links", "").split(";") if part.strip()]
        articles.append(Article.model_validate(row))
    return validate_collection(articles)


def demo_articles():
    articles = parse_csv((ROOT / "data/synthetic_articles.csv").read_text(encoding="utf-8"))
    for article in articles:
        article.url = f"https://example.com/articles/{article.id.lower()}"
        if article.id == "A01":
            article.existing_links = ["A04"]
        if article.id == "A20":
            article.eligible = False
    return articles


class Store:
    def __init__(self, path: Path, max_bytes=None):
        self.path, self.max_bytes = path, max_bytes
        path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as connection:
            connection.executescript("""
                PRAGMA journal_mode=WAL;
                CREATE TABLE IF NOT EXISTS articles (id TEXT PRIMARY KEY, payload TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS reviews (
                    source_id TEXT NOT NULL, target_id TEXT NOT NULL, decision TEXT NOT NULL,
                    note TEXT NOT NULL, updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    PRIMARY KEY (source_id, target_id)
                );
                CREATE TABLE IF NOT EXISTS metadata (key TEXT PRIMARY KEY, value TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS cluster_pillars (
                    group_id TEXT PRIMARY KEY, collection_revision TEXT NOT NULL, pillar_id TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS cluster_exclusions (
                    first_id TEXT NOT NULL, second_id TEXT NOT NULL, collection_revision TEXT NOT NULL,
                    PRIMARY KEY (first_id, second_id)
                );
                CREATE TABLE IF NOT EXISTS search_data (
                    id INTEGER PRIMARY KEY CHECK (id = 1), collection_revision TEXT NOT NULL,
                    dataset_hash TEXT NOT NULL, payload TEXT NOT NULL,
                    saved_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                );
                CREATE TABLE IF NOT EXISTS topic_decisions (
                    query TEXT PRIMARY KEY, collection_revision TEXT NOT NULL,
                    dataset_hash TEXT NOT NULL, decision TEXT NOT NULL,
                    chosen INTEGER NOT NULL, note TEXT NOT NULL,
                    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                );
                CREATE TABLE IF NOT EXISTS content_briefs (
                    query TEXT PRIMARY KEY, collection_revision TEXT NOT NULL,
                    dataset_hash TEXT NOT NULL, payload TEXT NOT NULL,
                    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                );
            """)
            if not connection.execute("SELECT 1 FROM metadata WHERE key='initialised'").fetchone():
                connection.executemany("INSERT INTO articles VALUES (?, ?)",
                                       [(a.id, a.model_dump_json()) for a in demo_articles()])
                connection.execute("INSERT INTO metadata VALUES ('initialised', 'true')")
            connection.execute("INSERT OR IGNORE INTO metadata VALUES ('revision', ?)", (secrets.token_hex(16),))

    @contextmanager
    def connect(self):
        connection = sqlite3.connect(self.path, timeout=1)
        try:
            if self.max_bytes:
                page_size = connection.execute('PRAGMA page_size').fetchone()[0]
                connection.execute(f'PRAGMA max_page_count={max(1, self.max_bytes // page_size)}')
            with connection:
                yield connection
        finally:
            connection.close()

    def revision(self):
        with self.connect() as connection:
            return connection.execute("SELECT value FROM metadata WHERE key='revision'").fetchone()[0]

    @staticmethod
    def bump_revision(connection):
        connection.execute("UPDATE metadata SET value=? WHERE key='revision'", (secrets.token_hex(16),))

    def articles(self):
        with self.connect() as connection:
            return [Article.model_validate_json(row[0]) for row in connection.execute("SELECT payload FROM articles ORDER BY id")]

    def replace(self, articles, before_commit=None):
        validate_collection(articles)
        with self.connect() as connection:
            connection.execute("DELETE FROM articles")
            connection.executemany("INSERT INTO articles VALUES (?, ?)", [(a.id, a.model_dump_json()) for a in articles])
            connection.execute("DELETE FROM reviews")
            connection.execute("DELETE FROM cluster_pillars")
            connection.execute("DELETE FROM cluster_exclusions")
            connection.execute("DELETE FROM search_data")
            connection.execute("DELETE FROM topic_decisions")
            connection.execute("DELETE FROM content_briefs")
            self.bump_revision(connection)
            if before_commit:
                before_commit()
        return len(articles)

    def save_article(self, article, before_commit=None):
        with self.connect() as connection:
            collection = [Article.model_validate_json(row[0]) for row in connection.execute("SELECT payload FROM articles")]
            if article.id not in {a.id for a in collection}:
                raise KeyError(article.id)
            validate_collection([article if a.id == article.id else a for a in collection])
            connection.execute("UPDATE articles SET payload=? WHERE id=?", (article.model_dump_json(), article.id))
            connection.execute("DELETE FROM reviews WHERE source_id=? OR target_id=?", (article.id, article.id))
            connection.execute("DELETE FROM cluster_pillars")
            connection.execute("DELETE FROM cluster_exclusions")
            connection.execute("DELETE FROM search_data")
            connection.execute("DELETE FROM topic_decisions")
            connection.execute("DELETE FROM content_briefs")
            self.bump_revision(connection)
            if before_commit:
                before_commit()

    def reviews(self):
        with self.connect() as connection:
            connection.row_factory = sqlite3.Row
            return [dict(row) for row in connection.execute("SELECT * FROM reviews ORDER BY updated_at DESC")]

    def search_data(self, revision):
        with self.connect() as connection:
            row = connection.execute(
                'SELECT dataset_hash,payload,saved_at FROM search_data WHERE id=1 AND collection_revision=?',
                (revision,)).fetchone()
            if row is None:
                return None
            return {'dataset_hash': row[0], 'payload': json.loads(row[1]), 'saved_at': row[2]}

    def save_search_data(self, revision, dataset_hash, payload, before_commit=None):
        with self.connect() as connection:
            current = connection.execute("SELECT value FROM metadata WHERE key='revision'").fetchone()[0]
            if current != revision:
                raise ValueError('The collection changed. Upload the reports again.')
            prior = connection.execute('SELECT dataset_hash FROM search_data WHERE id=1').fetchone()
            if prior is None or prior[0] != dataset_hash:
                connection.execute('DELETE FROM topic_decisions')
                connection.execute('DELETE FROM content_briefs')
            connection.execute('''INSERT INTO search_data (id,collection_revision,dataset_hash,payload)
                VALUES (1,?,?,?) ON CONFLICT(id) DO UPDATE SET
                collection_revision=excluded.collection_revision,dataset_hash=excluded.dataset_hash,
                payload=excluded.payload,saved_at=CURRENT_TIMESTAMP''',
                (revision, dataset_hash, json.dumps(payload, ensure_ascii=False)))
            if before_commit:
                before_commit()

    def topic_decisions(self, revision, dataset_hash):
        with self.connect() as connection:
            return {row[0]: {'decision': row[1], 'chosen': bool(row[2]), 'note': row[3]}
                    for row in connection.execute('''SELECT query,decision,chosen,note FROM topic_decisions
                        WHERE collection_revision=? AND dataset_hash=?''', (revision, dataset_hash))}

    def save_topic_decision(self, revision, dataset_hash, query, decision, chosen, note, before_commit=None):
        with self.connect() as connection:
            row = connection.execute('SELECT collection_revision,dataset_hash FROM search_data WHERE id=1').fetchone()
            if row != (revision, dataset_hash):
                raise ValueError('The saved reports changed. Reload the topic map before saving.')
            prior = connection.execute('SELECT decision,chosen FROM topic_decisions WHERE query=?', (query,)).fetchone()
            if prior != (decision, int(chosen)):
                connection.execute('DELETE FROM content_briefs WHERE query=?', (query,))
            connection.execute('''INSERT INTO topic_decisions
                (query,collection_revision,dataset_hash,decision,chosen,note) VALUES (?,?,?,?,?,?)
                ON CONFLICT(query) DO UPDATE SET collection_revision=excluded.collection_revision,
                dataset_hash=excluded.dataset_hash,decision=excluded.decision,
                chosen=excluded.chosen,note=excluded.note,updated_at=CURRENT_TIMESTAMP''',
                (query, revision, dataset_hash, decision, int(chosen), note))
            if before_commit:
                before_commit()

    def content_brief(self, revision, dataset_hash, query):
        with self.connect() as connection:
            row = connection.execute('''SELECT payload FROM content_briefs
                WHERE query=? AND collection_revision=? AND dataset_hash=?''',
                (query, revision, dataset_hash)).fetchone()
            return json.loads(row[0]) if row else None

    def save_content_brief(self, revision, dataset_hash, query, payload, before_commit=None):
        with self.connect() as connection:
            source = connection.execute('SELECT collection_revision,dataset_hash FROM search_data WHERE id=1').fetchone()
            choice = connection.execute('SELECT decision,chosen FROM topic_decisions WHERE query=?', (query,)).fetchone()
            if source != (revision, dataset_hash) or choice not in {('new', 1), ('refresh', 1)}:
                raise ValueError('The selected topic changed. Reload its brief before saving.')
            connection.execute('''INSERT INTO content_briefs
                (query,collection_revision,dataset_hash,payload) VALUES (?,?,?,?)
                ON CONFLICT(query) DO UPDATE SET collection_revision=excluded.collection_revision,
                dataset_hash=excluded.dataset_hash,payload=excluded.payload,updated_at=CURRENT_TIMESTAMP''',
                (query, revision, dataset_hash, json.dumps(payload, ensure_ascii=False)))
            if before_commit:
                before_commit()

    def cluster_pillars(self, revision):
        with self.connect() as connection:
            return dict(connection.execute(
                "SELECT group_id,pillar_id FROM cluster_pillars WHERE collection_revision=?", (revision,)))

    def cluster_exclusions(self, revision):
        with self.connect() as connection:
            return [tuple(row) for row in connection.execute(
                'SELECT first_id,second_id FROM cluster_exclusions WHERE collection_revision=? ORDER BY first_id,second_id',
                (revision,))]

    def set_cluster_exclusion(self, first_id, second_id, revision, excluded, before_commit=None):
        first_id, second_id = sorted((first_id, second_id))
        with self.connect() as connection:
            if connection.execute("SELECT value FROM metadata WHERE key='revision'").fetchone()[0] != revision:
                raise ValueError('The collection changed. Run the cluster map again.')
            if excluded:
                connection.execute('INSERT OR IGNORE INTO cluster_exclusions VALUES (?,?,?)',
                                   (first_id, second_id, revision))
            else:
                connection.execute('DELETE FROM cluster_exclusions WHERE first_id=? AND second_id=?',
                                   (first_id, second_id))
            if before_commit:
                before_commit()

    def set_cluster_pillar(self, group_id, pillar_id, revision, before_commit=None):
        with self.connect() as connection:
            if connection.execute("SELECT value FROM metadata WHERE key='revision'").fetchone()[0] != revision:
                raise ValueError("The collection changed. Run the cluster map again.")
            if pillar_id is None:
                connection.execute("DELETE FROM cluster_pillars WHERE group_id=?", (group_id,))
            else:
                connection.execute("""INSERT INTO cluster_pillars VALUES (?,?,?)
                    ON CONFLICT(group_id) DO UPDATE SET collection_revision=excluded.collection_revision,
                    pillar_id=excluded.pillar_id""", (group_id, revision, pillar_id))
            if before_commit:
                before_commit()

    def review(self, review, before_commit=None):
        with self.connect() as connection:
            ids = {row[0] for row in connection.execute("SELECT id FROM articles")}
            if review.source_id not in ids or review.target_id not in ids:
                raise KeyError("Article not found")
            connection.execute("""INSERT INTO reviews (source_id,target_id,decision,note) VALUES (?,?,?,?)
                ON CONFLICT(source_id,target_id) DO UPDATE SET decision=excluded.decision,
                note=excluded.note,updated_at=CURRENT_TIMESTAMP""",
                (review.source_id, review.target_id, review.decision, review.note))
            if before_commit:
                before_commit()

    def export(self):
        stream = io.StringIO(newline="")
        writer = csv.DictWriter(stream, fieldnames=list(Article.model_fields))
        writer.writeheader()
        for article in self.articles():
            row = article.model_dump()
            row["existing_links"] = ";".join(row["existing_links"])
            # Avoid spreadsheet formulas when opening a downloaded CSV.
            for key, value in row.items():
                if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@")):
                    row[key] = "'" + value
            writer.writerow(row)
        return stream.getvalue()
