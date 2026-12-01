import re
from typing import Literal
from urllib.parse import urlparse

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

Method = Literal["embeddings", "tfidf", "compare"]


class Article(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    id: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")
    title: str = Field(min_length=1, max_length=200)
    body: str = Field(min_length=1, max_length=20000)
    topic: str = Field(default="", max_length=100)
    url: str = Field(default="", max_length=2048)
    eligible: bool = True
    existing_links: list[str] = Field(default_factory=list, max_length=100)

    @field_validator("url")
    @classmethod
    def safe_url(cls, value):
        if value and (urlparse(value).scheme not in {"http", "https"} or not urlparse(value).netloc):
            raise ValueError("URLs must begin with http:// or https:// and include a hostname.")
        return value

    @field_validator("existing_links")
    @classmethod
    def valid_links(cls, value):
        if any(not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", item) for item in value):
            raise ValueError("Existing links must be article IDs separated by semicolons in CSV files.")
        return list(dict.fromkeys(value))


class SearchRequest(BaseModel):
    query: str = Field(min_length=2, max_length=2000)
    method: Method = "embeddings"
    top_k: int = Field(default=5, ge=1, le=20)
    min_score: float = Field(default=0, ge=0, le=1)

    @field_validator("query")
    @classmethod
    def nonblank_query(cls, value):
        if len(value.strip()) < 2:
            raise ValueError("Enter at least two non-space characters.")
        return value.strip()


class LinkRequest(BaseModel):
    source_id: str = Field(min_length=1, max_length=64)
    method: Method = "embeddings"
    top_k: int = Field(default=5, ge=1, le=20)
    min_score: float = Field(default=0, ge=0, le=1)


class OverlapRequest(BaseModel):
    method: Literal["embeddings", "tfidf"] = "embeddings"
    threshold: float = Field(default=0.65, ge=0, le=1)
    limit: int = Field(default=20, ge=1, le=100)


class ClusterRequest(BaseModel):
    threshold: float = Field(default=0.60, ge=0.40, le=1)


class ClusterPillarRequest(ClusterRequest):
    group_id: str = Field(pattern=r'^[a-f0-9]{16}$')
    pillar_id: str | None = Field(default=None, max_length=64)


class ClusterPairRequest(ClusterRequest):
    first_id: str = Field(min_length=1, max_length=64, pattern=r'^[A-Za-z0-9_-]+$')
    second_id: str = Field(min_length=1, max_length=64, pattern=r'^[A-Za-z0-9_-]+$')
    excluded: bool

    @model_validator(mode='after')
    def distinct(self):
        if self.first_id == self.second_id:
            raise ValueError('Choose two different articles.')
        return self


class ContentIdeasRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    queries_csv: str = Field(min_length=1, max_length=300000)
    pages_csv: str = Field(min_length=1, max_length=300000)
    planner_csv: str = Field(min_length=1, max_length=1200000)
    queries_filename: str = Field(default='Queries.csv', max_length=120)
    pages_filename: str = Field(default='Pages.csv', max_length=120)
    planner_filename: str = Field(default='Keyword Planner.csv', max_length=120)
    page_report_zip_base64: str = Field(default='', max_length=500000)
    page_report_filename: str = Field(default='', max_length=120)


class ContentIdeaDecisionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    dataset_hash: str = Field(pattern=r'^[a-f0-9]{64}$')
    query: str = Field(min_length=2, max_length=200)
    decision: Literal['undecided', 'new', 'refresh', 'hold'] = 'undecided'
    chosen: bool = False
    note: str = Field(default='', max_length=500)

    @model_validator(mode='after')
    def valid_choice(self):
        if self.chosen and self.decision not in {'new', 'refresh'}:
            raise ValueError('Choose new or refresh before selecting a topic for a brief.')
        return self


class ContentBriefRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    dataset_hash: str = Field(pattern=r'^[a-f0-9]{64}$')
    query: str = Field(min_length=2, max_length=200)


class ContentBriefSaveRequest(ContentBriefRequest):
    focus_keyword: str = Field(min_length=2, max_length=200)
    seo_title: str = Field(min_length=1, max_length=120)
    slug: str = Field(default='', max_length=120, pattern=r'^[a-z0-9-]*$')
    meta_description: str = Field(default='', max_length=200)
    existing_url: str = Field(default='', max_length=2048)
    outline_notes: str = Field(default='', max_length=3000)
    pillar_mode: Literal['undecided', 'existing', 'new'] = 'undecided'
    pillar_id: str = Field(default='', max_length=64, pattern=r'^[A-Za-z0-9_-]*$')
    pillar_title: str = Field(default='', max_length=120)

    @model_validator(mode='after')
    def valid_pillar(self):
        if self.pillar_mode == 'existing' and not self.pillar_id:
            raise ValueError('Choose an existing article as the proposed pillar.')
        if self.pillar_mode == 'existing' and self.pillar_title:
            raise ValueError('Clear the new-pillar title when choosing an existing article.')
        if self.pillar_mode == 'new' and len(self.pillar_title) < 3:
            raise ValueError('Give the proposed new pillar a title.')
        if self.pillar_mode == 'new' and self.pillar_id:
            raise ValueError('Clear the existing-pillar selection when planning a new one.')
        if self.pillar_mode == 'undecided' and (self.pillar_id or self.pillar_title):
            raise ValueError('Clear the pillar fields or choose a pillar plan.')
        return self


class ContentDraftSaveRequest(ContentBriefRequest):
    plan_fingerprint: str = Field(pattern=r'^[a-f0-9]{24}$')
    draft_body: str = Field(default='', max_length=20000)


class ImportRequest(BaseModel):
    csv_text: str = Field(min_length=1, max_length=1500000)


class ReviewRequest(BaseModel):
    source_id: str = Field(min_length=1, max_length=64)
    target_id: str = Field(min_length=1, max_length=64)
    decision: Literal["useful", "not_useful", "pending"]
    note: str = Field(default="", max_length=1000)

    @model_validator(mode="after")
    def different_articles(self):
        if self.source_id == self.target_id:
            raise ValueError("A source and destination must be different articles.")
        return self


class LoginRequest(BaseModel):
    password: str = Field(min_length=1, max_length=512)


class FetchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    url: str = Field(min_length=1, max_length=2048)


class WebsiteStart(FetchRequest):
    method: Literal['auto', 'wordpress', 'sitemap'] = 'auto'


class WebsiteAction(BaseModel):
    model_config = ConfigDict(extra='forbid')
    run_id: str = Field(pattern=r'^[a-f0-9]{32}$')


class WebsiteSelection(WebsiteAction):
    ids: list[str] = Field(min_length=1, max_length=40)


class WebsiteImport(WebsiteAction):
    accept_partial: bool = False
