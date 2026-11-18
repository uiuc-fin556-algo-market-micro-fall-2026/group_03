"""Evaluation harness (phase 4e): scores the system against the sealed synthetic truth.

The only non-test code besides the generator allowed to read ``truth/`` (CLAUDE.md rule 3), and
only through :mod:`harness.eval.truth_access`. Nothing outside this package imports it.
"""
