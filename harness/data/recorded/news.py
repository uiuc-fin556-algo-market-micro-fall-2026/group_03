"""Team-written summaries -> canonical ``documents``, tagged with actors; actors -> entities.

Point-in-time rules (phase-7.md §7b):

- ``published_at`` is when the document became public. A date-only value is the END of that day in
  ``date_only_tz`` (conservative). A naive time is an error.
- ``time_checks``: no document may be earlier than the times the team recorded for it in other
  files.
- ``time_shifts``: documents flagged by a note move later by a fixed number of hours, never earlier.

Actor tags are deterministic (code, no LLM): the actors named for the document's URL in a tag
source, plus every actor whose match strings appear in the title or text as whole words
(case-sensitive), plus whatever those actors imply. See docs/decisions.md, "Recorded dataset:
entities, actors and document tags".
"""

from __future__ import annotations

import csv
import io
import json
import re
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import pandas as pd

from harness.core.timeutils import ensure_utc
from harness.data.recorded.config import ActorsConfig, NewsConfig
from harness.data.recorded.kalshi import RecordedDataError

DOC_KEYS = {"doc_id", "published_at", "source_type", "source_url", "actor_ids", "title", "text"}
_DATE_ONLY = re.compile(r"\d{4}-\d{2}-\d{2}")


@dataclass
class NewsStats:
    documents: int = 0
    shifted: list[str] = field(default_factory=list)  # doc ids moved later
    date_only: list[str] = field(default_factory=list)  # doc ids whose time was a bare date
    untagged: int = 0
    per_actor: dict[str, int] = field(default_factory=dict)
    tagged_by_source: int = 0  # documents with at least one actor from a tag source


def parse_time(value: Any, date_only_tz: str) -> tuple[datetime, bool]:
    """``(UTC time, was_date_only)``. A bare date is the end of that day in ``date_only_tz``."""
    if not isinstance(value, str) or not value.strip():
        raise RecordedDataError(f"expected an ISO time string, got {value!r}")
    text = value.strip()
    if _DATE_ONLY.fullmatch(text):
        day = datetime.fromisoformat(text).date()
        end = datetime.combine(day, time(23, 59, 59, 999999), tzinfo=ZoneInfo(date_only_tz))
        return ensure_utc(end), True
    parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise RecordedDataError(f"naive time not allowed: {value!r}")
    return ensure_utc(parsed), False


def read_jsonl(raw: bytes) -> list[dict[str, Any]]:
    rows = []
    for n, line in enumerate(raw.decode("utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        row = json.loads(line)
        if not isinstance(row, dict) or set(row) != DOC_KEYS:
            raise RecordedDataError(f"documents line {n}: keys must be exactly {sorted(DOC_KEYS)}")
        if not isinstance(row["actor_ids"], list):
            raise RecordedDataError(f"documents line {n}: actor_ids must be a JSON list")
        rows.append(row)
    return rows


def read_tsv(raw: bytes) -> list[dict[str, str]]:
    reader = csv.DictReader(io.StringIO(raw.decode("utf-8")), delimiter="\t")
    return [{k: (v or "") for k, v in row.items() if k is not None} for row in reader]


def _by_url(rows: list[dict[str, str]], url_column: str, file: str) -> dict[str, dict[str, str]]:
    out: dict[str, dict[str, str]] = {}
    for r in rows:
        url = r.get(url_column, "")
        if not url:
            raise RecordedDataError(f"{file}: row without {url_column}")
        if url in out:
            raise RecordedDataError(f"{file}: {url} listed twice")
        out[url] = r
    return out


def _names_in_cell(cell: str) -> list[str]:
    """``"Ann Lee (X, race); Bo Kim (Y, race)"`` -> ``["Ann Lee", "Bo Kim"]``."""
    return [part.split("(", 1)[0].strip() for part in cell.split(";") if part.strip()]


def _closure(ids: set[str], implies: dict[str, list[str]]) -> set[str]:
    out, todo = set(ids), list(ids)
    while todo:
        for nxt in implies.get(todo.pop(), []):
            if nxt not in out:
                out.add(nxt)
                todo.append(nxt)
    return out


def documents_table(
    rows: list[dict[str, Any]],
    tsvs: dict[str, list[dict[str, str]]],
    cfg: NewsConfig,
    actors: ActorsConfig,
) -> tuple[pd.DataFrame, NewsStats]:
    stats = NewsStats(documents=len(rows))
    ids = [r["doc_id"] for r in rows]
    if len(set(ids)) != len(ids):
        raise RecordedDataError("duplicate doc_id")

    # Times, checked against the team's other records, then shifted later where flagged.
    times: dict[str, datetime] = {}
    for r in rows:
        t, date_only = parse_time(r["published_at"], cfg.date_only_tz)
        times[r["doc_id"]] = t
        if date_only:
            stats.date_only.append(r["doc_id"])
    url_of = {r["doc_id"]: r["source_url"] for r in rows}
    problems = []
    for chk in cfg.time_checks:
        table = _by_url(tsvs[chk.file], chk.url_column, chk.file)
        for doc_id, url in url_of.items():
            if url in table and table[url].get(chk.column):
                floor, _ = parse_time(table[url][chk.column], cfg.date_only_tz)
                if times[doc_id] < floor:
                    problems.append(f"{doc_id}: {times[doc_id]} < {chk.file}.{chk.column} {floor}")
    if problems:
        raise RecordedDataError("documents earlier than the team's records: " + "; ".join(problems))
    for sh in cfg.time_shifts:
        table = _by_url(tsvs[sh.file], sh.url_column, sh.file)
        flagged = {u for u, r in table.items() if sh.note_contains in r.get(sh.column, "")}
        for doc_id, url in url_of.items():
            if url in flagged and doc_id not in stats.shifted:
                times[doc_id] = times[doc_id] + timedelta(hours=sh.hours)
                stats.shifted.append(doc_id)

    # Actor tags.
    by_name = {a.name: a.actor_id for a in actors.actors}
    implies = {a.actor_id: a.implies for a in actors.actors}
    patterns = {
        a.actor_id: [re.compile(r"(?<!\w)" + re.escape(s) + r"(?!\w)") for s in a.match_strings]
        for a in actors.actors
    }
    source_tags: dict[str, set[str]] = {}
    for src in actors.tag_sources:
        for url, r in _by_url(tsvs[src.file], src.url_column, src.file).items():
            for name in _names_in_cell(r.get(src.names_column, "")):
                if name not in by_name:
                    if src.unknown_names == "ignore":
                        continue
                    raise RecordedDataError(f"{src.file}: {name!r} is not an actor")
                source_tags.setdefault(url, set()).add(by_name[name])

    counts: Counter[str] = Counter()
    out = []
    for r in rows:
        body = f"{r['title']}\n{r['text']}"
        tags = set(r["actor_ids"]) | source_tags.get(r["source_url"], set())
        if source_tags.get(r["source_url"]):
            stats.tagged_by_source += 1
        tags |= {aid for aid, pats in patterns.items() if any(p.search(body) for p in pats)}
        tags = _closure(tags, implies)
        unknown = tags - set(implies)
        if unknown:
            raise RecordedDataError(f"{r['doc_id']}: unknown actor ids {sorted(unknown)}")
        counts.update(tags)
        stats.untagged += not tags
        out.append({**r, "published_at": times[r["doc_id"]], "actor_ids": sorted(tags)})
    stats.per_actor = {a.actor_id: counts.get(a.actor_id, 0) for a in actors.actors}
    df = pd.DataFrame(out, columns=sorted(DOC_KEYS))
    df = df.sort_values(["published_at", "doc_id"], kind="mergesort").reset_index(drop=True)
    return df, stats


def actor_entities(actors: ActorsConfig) -> pd.DataFrame:
    return pd.DataFrame(
        [
            {
                "entity_id": a.actor_id,
                "kind": "actor",
                "name": a.name,
                "attributes_json": json.dumps(a.attributes, sort_keys=True, ensure_ascii=False),
            }
            for a in actors.actors
        ]
    )
