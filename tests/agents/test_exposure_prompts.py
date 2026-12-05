"""7c v2: the exposure-reasoning prompt sections are generic and sector-neutral, and absent when
the setting is off (the prompts are then exactly the v1 templates)."""

from __future__ import annotations

import re
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

import pytest
import yaml

from harness.agents import prompts
from harness.agents.roles import exposure_addenda
from harness.core.scenario_config import load_scenario
from harness.tools.control import TOOLS

ROOT = Path(__file__).resolve().parents[2]
ADDENDA = ("exposure_reasoning", "exposure_review")
# 7c v2.1: held to the same rule (generic, sector-neutral)
V21_ADDENDA = (
    "commit_to_views",
    "commit_to_views_review",
    "stance_doc_coverage",
    "exposure_widen_sd",
    "scoped_drivers",  # 7c v3
)
DOMAIN = re.compile(r"election|senate|house|candidate|party|congress", re.IGNORECASE)
# Sector words: none may appear, so the text cannot steer towards a sector (v1's moves included).
SECTORS = re.compile(
    r"power|energy|utilit|grid|electric|data.?cent|semiconductor|chip|\bAI\b|artificial|"
    r"tech|bank|financ|health|pharma|drug|insur|consumer|retail|food|beverage|restaurant|"
    r"tariff|trade|export|defen[cs]e|oil|gas|nuclear|infrastructure|industrial|manufactur",
    re.IGNORECASE,
)


def _texts() -> dict[str, str]:
    out = {a: prompts.load_addendum(a) for a in (*ADDENDA, *V21_ADDENDA)}
    tool = next(t for t in TOOLS if t.name == "propose_exposure_estimate")
    out["tool"] = tool.spec().description + str(tool.spec().input_schema)
    return out


def _names() -> tuple[set[str], set[str]]:
    """Tickers (case-sensitive) and company / category / subcategory words from the targets file."""
    raw = yaml.safe_load((ROOT / "scenarios/midterms_2026_real.targets.yaml").read_text("utf-8"))
    tickers = {t["ticker"] for t in raw["targets"]}
    words = {str(t[k]) for t in raw["targets"] for k in ("company", "category", "subcategory")}
    return tickers, words


@pytest.mark.parametrize("name", [*ADDENDA, *V21_ADDENDA, "tool"])
def test_exposure_texts_are_generic_and_sector_neutral(name: str) -> None:
    text = _texts()[name]
    assert not DOMAIN.findall(text), DOMAIN.findall(text)
    assert not SECTORS.findall(text), SECTORS.findall(text)
    tickers, words = _names()
    assert not [t for t in tickers if re.search(rf"\b{re.escape(t)}\b", text)]
    assert not [w for w in words if w.lower() in text.lower()]


def test_addenda_have_no_placeholders_and_unknown_ones_fail() -> None:
    for a in (*ADDENDA, *V21_ADDENDA):
        assert "{{" not in prompts.load_addendum(a)
    with pytest.raises(ValueError):
        prompts.load_addendum("nope")


def test_without_addenda_the_prompt_is_the_template() -> None:
    plain = prompts.render("impact_analyst", scenario="S", context="C")
    assert plain == prompts.load_template("impact_analyst").replace("{{scenario}}", "S").replace(
        "{{context}}", "C"
    )
    extended = prompts.render("impact_analyst", scenario="S", context="C", addenda=ADDENDA[:1])
    assert extended == plain + prompts.load_addendum("exposure_reasoning")


def test_the_addendum_follows_the_setting() -> None:
    cfg = load_scenario(
        ROOT / "tests/fixtures/scenarios/mini_synthetic.yaml",
        created_at=datetime(2026, 11, 2, tzinfo=UTC),
    )
    assert exposure_addenda(cfg) == ()
    on = replace(cfg, research=cfg.research.model_copy(update={"exposure_reasoning": True}))
    assert exposure_addenda(on) == ("exposure_reasoning",)
