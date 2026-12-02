"""Recorded real data: raw files -> the canonical dataset format (phase 7b).

The builder is generic. Every domain-specific word (contract names, actor roles, ...) comes from the
scenario's companion YAML files; this package holds none (CLAUDE.md "Do not"). It is a dataset
producer, like the synthetic generator: it reads raw files and writes a dataset with
:mod:`harness.data.schema`. Agents, tools and analysis code never import it.

See ``docs/phases/phase-7.md`` §7b and ``docs/data-sources.md``.
"""
