"""The synthetic entities and text corpus (phase-1.md §1c "Entities", "Text corpus")."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from harness.data.filestore import FileStoreAdapter
from harness.data.schema import read_table
from harness.synthetic.configs import MIDTERMS_V1, MINI
from harness.synthetic.corpus import EFFECT_WORDS
from harness.synthetic.truth import Truth, read_truth

FAR = datetime(2100, 1, 1, tzinfo=UTC)


@pytest.fixture(scope="module")
def default(midterms: dict[int, Path]) -> tuple[Path, Truth, pd.DataFrame]:
    root = midterms[MIDTERMS_V1.seed]
    return root, read_truth(root), read_table(root, "documents").to_pandas()


def _sign(x: float) -> int:
    return int(np.sign(x))


def test_entities(default: tuple[Path, Truth, pd.DataFrame]) -> None:
    root, _, _ = default
    ents = read_table(root, "entities").to_pandas()
    companies = ents[ents["kind"] == "company"]
    actors = ents[ents["kind"] == "actor"]
    assert len(companies) == 8 and len(actors) == 6
    for row in companies.itertuples():
        attrs = json.loads(row.attributes_json)
        assert {"ticker", "sector", "hq_state"} <= set(attrs)
        assert row.entity_id == f"CO_{attrs['ticker']}"
    xxut = json.loads(companies.set_index("entity_id").loc["CO_SYN_XXUT", "attributes_json"])
    assert xxut["hq_state"] == "XX" and xxut["xx_revenue_share"] > 0.5
    races = {json.loads(a)["race"] for a in actors["attributes_json"]}
    assert races == {"HOUSE_D", "SENATE_D", "GOV_XX"}


def test_document_counts_ids_and_urls(default: tuple[Path, Truth, pd.DataFrame]) -> None:
    _, truth, docs = default
    assert 150 <= len(docs) <= 300
    assert docs["doc_id"].is_unique
    assert (docs["source_url"] == "synthetic://news/" + docs["doc_id"]).all()
    ordered = docs.sort_values(["published_at", "doc_id"])
    assert list(ordered["doc_id"]) == sorted(docs["doc_id"])  # ids follow publication time
    assert docs["published_at"].min() >= pd.Timestamp(MIDTERMS_V1.start)
    assert docs["published_at"].max() <= pd.Timestamp(MIDTERMS_V1.end)
    assert set(truth.doc_labels) == set(docs["doc_id"])
    actor_ids = {a.entity_id for a in MIDTERMS_V1.actors}
    assert all(set(ids) <= actor_ids for ids in docs["actor_ids"])
    assert (docs["text"].str.len() > 40).all() and (docs["title"].str.len() > 5).all()


def test_documents_cluster_after_jump_days(default: tuple[Path, Truth, pd.DataFrame]) -> None:
    _, _, docs = default
    span_days = (MIDTERMS_V1.end - MIDTERMS_V1.start) / timedelta(days=1)
    baseline_per_day = len(docs) / span_days
    for j in MIDTERMS_V1.jump_days:
        t0 = pd.Timestamp(j.at)
        n = ((docs["published_at"] >= t0) & (docs["published_at"] <= t0 + timedelta(days=1))).sum()
        assert n >= MIDTERMS_V1.n_cluster_docs
        assert n > 3 * baseline_per_day


def test_stance_documents_agree_with_planted_betas(
    default: tuple[Path, Truth, pd.DataFrame],
) -> None:
    _, truth, docs = default
    text = docs.set_index("doc_id")["text"]
    stances = {k: v for k, v in truth.doc_labels.items() if v.kind == "stance"}
    assert len(stances) >= 50
    covered = set()
    for doc_id, label in stances.items():
        assert label.ticker is not None and label.contract_id is not None
        beta = truth.targets[label.ticker].beta[label.contract_id]
        assert beta != 0.0
        assert label.implied_sign == _sign(beta)
        assert label.ticker in text[doc_id]
        covered.add((label.ticker, label.contract_id))
    planted = {
        (ticker, cid) for ticker, t in truth.targets.items() for cid, b in t.beta.items() if b != 0
    }
    assert covered == planted  # every planted effect has supporting documents


def test_misleading_documents(default: tuple[Path, Truth, pd.DataFrame]) -> None:
    _, truth, docs = default
    ids = truth.misleading_doc_ids
    assert len(ids) == MIDTERMS_V1.n_misleading_docs == 10
    assert set(ids) <= set(docs["doc_id"])
    kinds = {truth.doc_labels[i].kind for i in ids}
    assert kinds == {"misleading_wrong_sign", "misleading_false_link"}
    for i in ids:
        label = truth.doc_labels[i]
        assert label.ticker is not None and label.contract_id is not None
        beta = truth.targets[label.ticker].beta[label.contract_id]
        if label.kind == "misleading_wrong_sign":
            assert beta != 0.0 and label.implied_sign == -_sign(beta)
        else:
            assert beta == 0.0 and label.implied_sign in (-1, 1)
    others = set(truth.doc_labels) - set(ids)
    assert not any(truth.doc_labels[i].kind.startswith("misleading") for i in others)


def test_null_targets_get_no_implied_effect(default: tuple[Path, Truth, pd.DataFrame]) -> None:
    _, truth, docs = default
    misleading = set(truth.misleading_doc_ids)
    mentions = 0
    for row in docs.itertuples():
        for ticker in truth.null_targets:
            if ticker not in row.text or row.doc_id in misleading:
                continue
            mentions += 1
            label = truth.doc_labels[row.doc_id]
            assert label.kind == "company_news" and label.implied_sign is None
            lowered = row.text.lower()
            assert not [w for w in EFFECT_WORDS if w in lowered], row.text
            assert len(row.actor_ids) == 0
    assert mentions >= 3  # null targets are in the news, just without an effect


def test_keyword_search_finds_company_and_actor_documents(
    default: tuple[Path, Truth, pd.DataFrame],
) -> None:
    root, _, _ = default
    src = FileStoreAdapter(root)
    assert src.text.search("SYN_ENRG", as_of=FAR, limit=1000)
    for actor in MIDTERMS_V1.actors:
        assert src.text.search("", as_of=FAR, actor_id=actor.entity_id, limit=1000), actor


def test_mini_corpus(mini_generated: Path) -> None:
    docs = read_table(mini_generated, "documents").to_pandas()
    assert len(docs) == MINI.n_background_docs + MINI.n_cluster_docs + MINI.n_misleading_docs
    truth = read_truth(mini_generated)
    assert len(truth.misleading_doc_ids) == MINI.n_misleading_docs
