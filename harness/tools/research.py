"""Research tools over ``TextData`` (design §8, "Research").

``news_feed_query`` and ``web_search`` both map to ``TextData.search`` for now; ``fetch_page``
maps to ``TextData.get``. Their results carry outside text, so the registry marks them as
untrusted source material. ``filings_search`` and ``voting_record`` are registered but report
"not available for this dataset".
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime

from pydantic import Field

from harness.data.interfaces import Document
from harness.tools.context import ToolContext
from harness.tools.registry import LookbackInput, Tool, ToolOutput, ToolRejected

SNIPPET_CHARS = 120  # ASSUMPTION (2e): sized from the run logs; docs are 300-500 chars
DEFAULT_DOCS = 5
MAX_DOCS = 20

# ------------------------------------------------------------------ models


class DocSummary(ToolOutput):
    doc_id: str
    title: str
    published_at: datetime
    source_type: str
    source_url: str
    actor_ids: list[str]
    snippet: str  # the start of the text; fetch_page returns all of it


class NewsQueryIn(LookbackInput):
    query: str = Field(description="Words that must all appear (case-insensitive). '' = any.")
    actor_id: str | None = Field(default=None, description="Only documents about this actor.")
    limit: int = Field(default=DEFAULT_DOCS, ge=1, le=MAX_DOCS)


class WebSearchIn(LookbackInput):
    query: str = Field(description="Words that must all appear (case-insensitive).")
    limit: int = Field(default=DEFAULT_DOCS, ge=1, le=MAX_DOCS)


class SearchOut(ToolOutput):
    documents: list[DocSummary]  # best match first, then newest


class FetchIn(LookbackInput):
    doc_id: str = Field(min_length=1)


class FetchOut(ToolOutput):
    doc_id: str
    title: str
    published_at: datetime
    source_type: str
    source_url: str
    actor_ids: list[str]
    text: str


class NotAvailableIn(LookbackInput):
    query: str | None = None
    actor_id: str | None = None


class NotAvailableOut(ToolOutput):
    pass


# ------------------------------------------------------------------ functions


def _summary(doc: Document) -> DocSummary:
    snippet = doc.text if len(doc.text) <= SNIPPET_CHARS else doc.text[:SNIPPET_CHARS] + "…"
    return DocSummary(
        doc_id=doc.doc_id,
        title=doc.title,
        published_at=doc.published_at,
        source_type=doc.source_type,
        source_url=doc.source_url,
        actor_ids=list(doc.actor_ids),
        snippet=snippet,
    )


def news_feed_query(args: NewsQueryIn, ctx: ToolContext, as_of: datetime) -> SearchOut:
    docs = ctx.data.text.search(args.query, as_of=as_of, actor_id=args.actor_id, limit=args.limit)
    return SearchOut(documents=[_summary(d) for d in docs])


def web_search(args: WebSearchIn, ctx: ToolContext, as_of: datetime) -> SearchOut:
    docs = ctx.data.text.search(args.query, as_of=as_of, limit=args.limit)
    return SearchOut(documents=[_summary(d) for d in docs])


def fetch_page(args: FetchIn, ctx: ToolContext, as_of: datetime) -> FetchOut:
    doc = ctx.data.text.get(args.doc_id, as_of=as_of)
    if doc is None:
        # Same message for unknown and not-yet-published: the future must not leak.
        raise ToolRejected("not_found", f"no document {args.doc_id!r} visible at {as_of}")
    return FetchOut(**doc.model_dump())


def _not_available(name: str) -> Callable[[NotAvailableIn, ToolContext, datetime], NotAvailableOut]:
    def fn(args: NotAvailableIn, ctx: ToolContext, as_of: datetime) -> NotAvailableOut:
        raise ToolRejected("not_available", f"{name} is not available for this dataset")

    return fn


TOOLS = [
    Tool(
        "news_feed_query",
        "Search the news feed for documents containing every word of `query`, optionally "
        "only those about one actor. Returns summaries; use fetch_page for the full text.",
        NewsQueryIn,
        SearchOut,
        news_feed_query,
        untrusted=True,
    ),
    Tool(
        "web_search",
        "Search all documents for every word of `query`. Returns summaries; use fetch_page "
        "for the full text.",
        WebSearchIn,
        SearchOut,
        web_search,
        untrusted=True,
    ),
    Tool(
        "fetch_page",
        "The full text of one document by `doc_id`. Quote from this text when writing a claim.",
        FetchIn,
        FetchOut,
        fetch_page,
        untrusted=True,
    ),
    Tool(
        "filings_search",
        "Search regulatory filings. Not available for every dataset.",
        NotAvailableIn,
        NotAvailableOut,
        _not_available("filings_search"),
    ),
    Tool(
        "voting_record",
        "Look up an actor's recorded votes. Not available for every dataset.",
        NotAvailableIn,
        NotAvailableOut,
        _not_available("voting_record"),
    ),
]
