"""Shared helpers: build small synthetic usage CSVs and run the pipeline on them."""

from __future__ import annotations

import sys
from datetime import date
from pathlib import Path
from typing import Any

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from finops.config import load_config  # noqa: E402
from finops.loaders import CsvSource  # noqa: E402
from finops.pipeline import PipelineResult, run_pipeline  # noqa: E402
from finops.synthetic import RAW_COLUMNS  # noqa: E402

DEFAULT_ROW: dict[str, Any] = {
    "username": "alice", "user_id": "1", "product": "copilot", "sku": "copilot_ai_credits",
    "model": "gpt-5", "unit_type": "ai_credits", "applied_cost_per_quantity": 0.04,
    "discount_amount": 0, "total_monthly_quota": 100000, "organization": "example-org",
    "app_client_id": "vscode-chat", "repository": "example-org/web", "cost_center_name": "CC-1",
    "aic_quantity": 0, "aic_gross_amount": 0, "input": 1000, "output": 200, "image_input": 0,
    "image_output": 0, "cache_read": 500, "cache_write": 50, "Month": "bogus",
    "Department": "Eng", "Cost_Center_Clean": "CC-1 Clean", "*Rate Efficiency": "0.5",
    "*Overage Exposure": "999", "Director": "Dana",
}


def make_row(day: str, net: float, **kw: Any) -> dict[str, Any]:
    """One usage row. gross defaults to net; quantity defaults to net / 0.04."""
    row = dict(DEFAULT_ROW)
    row.update({"date": day, "net_amount": net, "gross_amount": kw.pop("gross", net),
                "quantity": kw.pop("quantity", round(net / 0.04, 6))})
    row.update(kw)
    return row


def daily_rows(month: str, days: int, net_per_day: float | list[float], **kw: Any) -> list[dict[str, Any]]:
    """Rows on days 1..days of month with a constant or per-day net cost."""
    values = net_per_day if isinstance(net_per_day, list) else [net_per_day] * days
    return [make_row(f"{month}-{i + 1:02d}", v, **kw) for i, v in enumerate(values)]


def write_csv(tmp_path: Path, rows: list[dict[str, Any]], name: str = "usage.csv") -> Path:
    path = tmp_path / name
    pd.DataFrame(rows, columns=RAW_COLUMNS).to_csv(path, index=False)
    return path


@pytest.fixture
def run(tmp_path: Path):
    """Return a function that writes rows to a CSV and runs the pipeline."""

    def _run(rows: list[dict[str, Any]], as_of: str, overrides: dict[str, Any] | None = None,
             mapping: Path | None = None, write: bool = False) -> PipelineResult:
        csv = write_csv(tmp_path, rows)
        cfg = load_config(overrides=overrides)
        out = tmp_path / "out" if write else None
        return run_pipeline(CsvSource(csv), cfg, date.fromisoformat(as_of), out, mapping)

    return _run
