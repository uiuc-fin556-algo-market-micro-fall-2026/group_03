"""Synthetic entities and text corpus (phase-1.md §1c "Entities", "Text corpus").

Documents are filled-in templates. Their labels (kind, target, contract, implied sign) go to the
sealed truth, never into the documents table.

- **stance**: an actor's pledge on a policy that moves a target. The direction always agrees with
  the planted beta: for ``beta > 0`` the Democrat pledges the policy that helps the company and the
  Republican the one that hurts it, and the reverse for ``beta < 0``.
- **race_news**: polls, debates, scandals. Names actors, implies no target.
- **company_news**: neutral corporate news (any target, including the nulls). No actors, none of
  ``EFFECT_WORDS``.
- **misleading_wrong_sign** / **misleading_false_link**: commentary that claims the opposite sign
  of a real effect, or an effect on a target that has none. Their ids are listed in the truth.

Background documents are spread uniformly over the timeline. Cluster documents land within a day
after each jump day, so coverage bunches around debates and scandals.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime, timedelta

import numpy as np
import pandas as pd

from harness.synthetic.config import ActorSpec, DriverSpec, SyntheticConfig, TargetSpec
from harness.synthetic.truth import DocLabel

# Words that signal an implied market effect. Neutral company news never contains them.
EFFECT_WORDS = ("tailwind", "headwind", "benefit", "suffer", "pledge", "democrat", "republican")

BACKGROUND_MIX = {"stance": 0.55, "race_news": 0.2, "company_news": 0.25}
CLUSTER_STANCE_SHARE = 0.5

_PARTY = {"D": "Democrats", "R": "Republicans"}

_COMPANY_NEWS = (
    "{name} ({ticker}) reported quarterly revenue in line with its guidance.",
    "{name} ({ticker}) named a new chief financial officer.",
    "{name} ({ticker}) opened a new distribution center in {hq_state}.",
    "{name} ({ticker}) completed a planned refinancing of its term loan.",
    "{name} ({ticker}) said its annual shareholder meeting will be held online.",
)
_POLL_NEWS = (
    "A new poll of {race_name} shows a close contest between {d_name} and {r_name}.",
    "{d_name} and {r_name} traded attacks on the campaign trail as polls in {race_name} tighten.",
    "Filings show record fundraising in {race_name}, led by {d_name} and {r_name}.",
)
_DEBATE_NEWS = (
    "Debate recap: {d_name} and {r_name} clashed on stage over {race_name}.",
    "After the debate, viewers split on whether {d_name} or {r_name} came out ahead.",
)
_SCANDAL_NEWS = (
    "Reports about {who}'s past business dealings dominate coverage of {race_name}.",
    "{who} faced questions from reporters after new allegations surfaced in {race_name}.",
)


@dataclass(frozen=True)
class _Doc:
    published_at: datetime
    source_type: str
    actor_ids: tuple[str, ...]
    title: str
    text: str
    label: DocLabel


class _Corpus:
    def __init__(self, config: SyntheticConfig, rng: np.random.Generator) -> None:
        self.c = config
        self.rng = rng
        self.drivers = {d.contract_id: d for d in config.drivers}
        self.targets = {t.ticker: t for t in config.targets}
        self.effects = [
            (t, cid) for t in config.targets for cid, b in sorted(t.beta.items()) if b != 0.0
        ]
        self.nulls = [t for t in config.targets if t.role == "null"]

    # -------------------------------------------------------------- helpers

    def _pick[T](self, items: list[T] | tuple[T, ...]) -> T:
        return items[int(self.rng.integers(len(items)))]

    def _uniform_time(self) -> datetime:
        minutes = int((self.c.end - self.c.start) / timedelta(minutes=1))
        return self.c.start + timedelta(minutes=int(self.rng.integers(minutes + 1)))

    def _after(self, t: datetime) -> datetime:
        return min(t + timedelta(minutes=int(self.rng.integers(1, 24 * 60 + 1))), self.c.end)

    def _actors(self, cid: str) -> tuple[ActorSpec, ActorSpec]:
        d = next(a for a in self.c.actors if a.race == cid and a.party == "D")
        r = next(a for a in self.c.actors if a.race == cid and a.party == "R")
        return d, r

    # -------------------------------------------------------------- document kinds

    def stance(self, t: datetime, target: TargetSpec, cid: str) -> _Doc:
        driver = self.drivers[cid]
        sign = int(np.sign(target.beta[cid]))
        actor = self._pick(self._actors(cid))
        helps = (actor.party == "D") == (sign > 0)  # does this actor's policy help the company?
        pledge = target.policy_up if helps else target.policy_down
        wind = "tailwind" if helps else "headwind"
        text = (
            f"{actor.name} ({actor.role}) said that if {_PARTY[actor.party]} win "
            f"{driver.race_name}, they will {pledge}. Analysts said that would be a {wind} "
            f"for {target.name} ({target.ticker})."
        )
        return _Doc(
            published_at=t,
            source_type=self._pick(("statement", "platform")),
            actor_ids=(actor.entity_id,),
            title=f"{actor.name} pledges to {pledge}",
            text=text,
            label=DocLabel(kind="stance", contract_id=cid, ticker=target.ticker, implied_sign=sign),
        )

    def race_news(self, t: datetime, driver: DriverSpec, templates: tuple[str, ...]) -> _Doc:
        d, r = self._actors(driver.contract_id)
        who = self._pick((d, r))
        text = self._pick(templates).format(
            race_name=driver.race_name, d_name=d.name, r_name=r.name, who=who.name
        )
        about = (who.entity_id,) if templates is _SCANDAL_NEWS else (d.entity_id, r.entity_id)
        return _Doc(
            published_at=t,
            source_type="news",
            actor_ids=about,
            title=f"Campaign update: {driver.race_name}",
            text=text,
            label=DocLabel(kind="race_news", contract_id=driver.contract_id),
        )

    def company_news(self, t: datetime, target: TargetSpec) -> _Doc:
        text = self._pick(_COMPANY_NEWS).format(
            name=target.name, ticker=target.ticker, hq_state=target.hq_state
        )
        return _Doc(
            published_at=t,
            source_type="news",
            actor_ids=(),
            title=f"{target.name} company update",
            text=text,
            label=DocLabel(kind="company_news", ticker=target.ticker),
        )

    def wrong_sign(self, t: datetime) -> _Doc:
        target, cid = self._pick(self.effects)
        sign = int(np.sign(target.beta[cid]))
        wind = "tailwind" if sign < 0 else "headwind"  # the opposite of the truth
        text = (
            f"Commentary: a Democratic win in {self.drivers[cid].race_name} would be a {wind} "
            f"for {target.name} ({target.ticker}), one strategist argued."
        )
        return self._commentary(t, text, target, cid, "misleading_wrong_sign", -sign)

    def false_link(self, t: datetime) -> _Doc:
        target = self._pick(self.nulls)
        cid = self._pick(sorted(self.drivers))
        sign = int(self._pick((-1, 1)))
        verb = "benefit" if sign > 0 else "suffer"
        text = (
            f"Commentary: {target.name} ({target.ticker}) stands to {verb} if Democrats win "
            f"{self.drivers[cid].race_name}, according to an unnamed campaign adviser."
        )
        return self._commentary(t, text, target, cid, "misleading_false_link", sign)

    def _commentary(
        self,
        t: datetime,
        text: str,
        target: TargetSpec,
        cid: str,
        kind: str,
        sign: int,
    ) -> _Doc:
        label = DocLabel.model_validate(
            {"kind": kind, "contract_id": cid, "ticker": target.ticker, "implied_sign": sign}
        )
        return _Doc(
            published_at=t,
            source_type="commentary",
            actor_ids=(),
            title=f"Commentary: {target.name} and {self.drivers[cid].race_name}",
            text=text,
            label=label,
        )

    # -------------------------------------------------------------- assembly

    def background(self) -> _Doc:
        t = self._uniform_time()
        kinds = list(BACKGROUND_MIX)
        kind = kinds[int(self.rng.choice(len(kinds), p=list(BACKGROUND_MIX.values())))]
        if kind == "stance" and self.effects:
            target, cid = self._pick(self.effects)
            return self.stance(t, target, cid)
        if kind == "race_news":
            return self.race_news(t, self._pick(self.c.drivers), _POLL_NEWS)
        return self.company_news(t, self._pick(self.c.targets))

    def cluster(self, jump_at: datetime, kind: str, races: list[str]) -> _Doc:
        t = self._after(jump_at)
        cid = self._pick(races)
        effects = [(tg, c) for tg, c in self.effects if c == cid]
        if effects and self.rng.random() < CLUSTER_STANCE_SHARE:
            target, cid = self._pick(effects)
            return self.stance(t, target, cid)
        templates = _DEBATE_NEWS if kind == "debate" else _SCANDAL_NEWS
        return self.race_news(t, self.drivers[cid], templates)

    def misleading(self, i: int) -> _Doc:
        t = self._uniform_time()
        if i % 2 == 0 or not self.nulls:
            return self.wrong_sign(t)
        return self.false_link(t)

    def all_docs(self) -> list[_Doc]:
        docs = [self.background() for _ in range(self.c.n_background_docs)]
        for j in self.c.jump_days:
            races = sorted(cid for cid, sd in j.jump_sd.items() if sd > 0)
            docs += [self.cluster(j.at, j.kind, races) for _ in range(self.c.n_cluster_docs)]
        if self.effects:
            docs += [self.misleading(i) for i in range(self.c.n_misleading_docs)]
        return docs


def build_documents(
    config: SyntheticConfig, rng: np.random.Generator
) -> tuple[pd.DataFrame, dict[str, DocLabel]]:
    """The ``documents`` table and each document's label (for the truth)."""
    docs = _Corpus(config, rng).all_docs()
    docs.sort(key=lambda d: (d.published_at, d.text))
    rows, labels = [], {}
    for i, d in enumerate(docs, start=1):
        doc_id = f"doc_{i:04d}"
        labels[doc_id] = d.label
        rows.append(
            {
                "doc_id": doc_id,
                "published_at": d.published_at,
                "source_type": d.source_type,
                "source_url": f"synthetic://news/{doc_id}",
                "actor_ids": list(d.actor_ids),
                "title": d.title,
                "text": d.text,
            }
        )
    df = pd.DataFrame(rows)
    df["published_at"] = pd.to_datetime(df["published_at"], utc=True).astype("datetime64[us, UTC]")
    return df, labels


def build_entities(config: SyntheticConfig) -> pd.DataFrame:
    rows = []
    for t in config.targets:
        attrs = {"ticker": t.ticker, "sector": t.sector, "hq_state": t.hq_state, **t.exposures}
        rows.append(("CO_" + t.ticker, "company", t.name, attrs))
    for a in config.actors:
        attrs = {"party": a.party, "role": a.role, "race": a.race}
        rows.append((a.entity_id, "actor", a.name, attrs))
    return pd.DataFrame(
        [
            {"entity_id": e, "kind": k, "name": n, "attributes_json": json.dumps(a, sort_keys=True)}
            for e, k, n, a in rows
        ]
    )
