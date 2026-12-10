"""End-to-end pipeline: load, normalize, showback, tokenomics, unit economics, forecast, report."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

import pandas as pd

from .forecast import ForecastResult, complete_months, run_forecast
from .github_usage import csv_source_quality
from .loaders import CsvSource, DataSource, load_mapping
from .normalize import NormalizeResult, normalize
from .quality import build_quality
from .readout import ReportInputs
from .report import write_report
from .showback import build_showback
from .tokenomics import build_tokenomics
from .unit_economics import build_unit_economics

log = logging.getLogger(__name__)


@dataclass
class PipelineResult:
    """Outputs of a pipeline run, returned for tests and callers."""

    normalized: NormalizeResult
    showback: dict[str, pd.DataFrame]
    tokenomics: dict[str, pd.DataFrame]
    unit_economics: dict[str, Any]
    quality: dict[str, pd.DataFrame]
    forecast: ForecastResult
    paths: dict[str, Path]


def run_pipeline(
    source: DataSource,
    cfg: dict[str, Any],
    as_of: date,
    out_dir: Path | None,
    mapping_path: str | Path | None = None,
    source_quality: dict[str, pd.DataFrame] | None = None,
) -> PipelineResult:
    """Run every step. When out_dir is None nothing is written.

    source_quality holds the loader's Data_Quality tables (data source, rows by
    source, reconciliation). A CSV source gets its own when none are given.
    """
    raw = source.load()
    if source_quality is None:
        source_quality = csv_source_quality(source, len(raw)) if isinstance(source, CsvSource) else {}
    mapping = load_mapping(mapping_path)
    if mapping is None:
        log.info("No mapping file given. Using input Department, Cost_Center_Clean and Director columns.")
    norm = normalize(raw, cfg, as_of, mapping)
    df = norm.df
    if df.empty:
        raise ValueError("No usage rows remain after the date guard and as-of cutoff.")
    comp = complete_months(list(df["month"].unique()), as_of)
    showback = build_showback(df, comp, cfg)
    tokens = build_tokenomics(df, cfg)
    unit = build_unit_economics(df, comp, cfg)
    quality = build_quality(df, norm.stats, norm.excluded, cfg, source_quality)
    fc = run_forecast(df, as_of, cfg)
    for note in fc.notes:
        log.warning(note)
    paths: dict[str, Path] = {}
    if out_dir is not None:
        inp = ReportInputs(
            showback=showback,
            tokenomics=tokens,
            unit_economics=unit,
            quality=quality,
            forecast=fc,
            cfg=cfg,
            as_of=str(as_of),
            source=source.describe(),
            data_window=(df["date"].min().strftime("%Y-%m-%d"), df["date"].max().strftime("%Y-%m-%d")),
            usage=df,
        )
        paths = write_report(inp, out_dir)
    return PipelineResult(norm, showback, tokens, unit, quality, fc, paths)
