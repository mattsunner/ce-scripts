"""Data sources for GitHub Copilot usage data and the optional organizational mapping.

All usage loading goes through the DataSource interface so the CSV export used
today can be swapped for the GitHub REST API later without touching the rest
of the pipeline.
"""

from __future__ import annotations

import logging
from abc import ABC, abstractmethod
from pathlib import Path

import pandas as pd

log = logging.getLogger(__name__)


class DataSource(ABC):
    """Interface for anything that yields raw Copilot usage rows."""

    @abstractmethod
    def load(self) -> pd.DataFrame:
        """Return raw usage rows with the source's original column names."""

    @abstractmethod
    def describe(self) -> str:
        """Return a short plain-language description of the source for reports."""


class CsvSource(DataSource):
    """Usage rows from a CSV export of the GitHub Copilot AI usage report."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)

    def load(self) -> pd.DataFrame:
        """Read the CSV with every column as text. Typing happens in normalize."""
        if not self.path.exists():
            raise FileNotFoundError(f"Input file not found: {self.path}")
        df = pd.read_csv(self.path, dtype=str, keep_default_na=False, na_values=[""])
        log.info("Loaded %d rows from %s", len(df), self.path)
        return df

    def describe(self) -> str:
        return f"CSV export: {self.path.name}"


class ApiSource(DataSource):
    """Usage rows from the GitHub REST API. Not implemented yet.

    TODO: Implement against the GitHub billing usage REST API for the
    organization. Expected shape of the work:
      1. Authenticate with a token that has org billing read access
         (read from an environment variable, never from config files).
      2. Page through usage items for the requested date range.
      3. Map API field names onto the CSV export columns listed in the README
         so normalize.py can consume the result unchanged.
      4. Add retry with backoff for rate limiting.
    No network calls are made by this class today.
    """

    def __init__(self, organization: str, start_date: str | None = None, end_date: str | None = None) -> None:
        self.organization = organization
        self.start_date = start_date
        self.end_date = end_date

    def load(self) -> pd.DataFrame:
        raise NotImplementedError(
            "ApiSource is a stub. Use CsvSource until the GitHub REST API loader is built."
        )

    def describe(self) -> str:
        return f"GitHub REST API (not implemented): {self.organization}"


def load_mapping(path: str | Path | None) -> pd.DataFrame | None:
    """Load the optional organizational mapping file.

    Expected columns (case and spacing are normalized): username, cost_center_name,
    department, cost_center_clean, director. A row with username filled in is a
    user-level rule. A row with only cost_center_name filled in is a cost-center
    rule. User rules win over cost-center rules.

    Returns:
        The mapping frame with normalized headers, or None when no path is given.
    """
    if path is None:
        return None
    from .normalize import normalize_headers

    p = Path(path)
    if not p.exists():
        raise FileNotFoundError(f"Mapping file not found: {p}")
    df = pd.read_csv(p, dtype=str, keep_default_na=False, na_values=[""])
    df.columns = normalize_headers(df.columns)
    if "username" not in df.columns and "cost_center_name" not in df.columns:
        raise ValueError("Mapping file needs a username or cost_center_name column")
    for col in ("username", "cost_center_name", "department", "cost_center_clean", "director"):
        if col not in df.columns:
            df[col] = pd.NA
        df[col] = df[col].astype("string").str.strip().replace("", pd.NA)
    log.info("Loaded %d mapping rows from %s", len(df), p)
    return df
