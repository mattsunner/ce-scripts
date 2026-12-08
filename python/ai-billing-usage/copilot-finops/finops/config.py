"""Configuration loading with defaults and a deep merge of an optional YAML file."""

from __future__ import annotations

import copy
from pathlib import Path
from typing import Any

DEFAULTS: dict[str, Any] = {
    "data_start_date": "2026-06-01",
    "output_dir": "output",
    "forecast": {
        "percentile": 0.85,
        "lookback_months": None,
        "min_active_days": 5,
        "horizon_months": 3,
        "min_months_for_trend": 3,
        "spike_ratio_basis": "baseline",
        "mape_cap": 1.0,
    },
    "showback": {"top_n_users": 25},
    "pdf": {"max_months": 12},
    "concentration": {"top_user_share": 0.10, "top_repos": 5},
    "unit_economics": {
        "substitutions": {},
        "shift_shares": [0.10, 0.25, 0.50],
    },
    "metrics": {
        "rate_efficiency": {
            "numerator": "net_amount",
            "denominator": "gross_amount",
            "description": (
                "rate_efficiency = net_amount / gross_amount, the share of list price "
                "actually paid. Null when gross_amount is 0. Group values are weighted: "
                "sum(net_amount) / sum(gross_amount)."
            ),
        },
        "overage_exposure": {
            "method": "chronological",
            "quota_column": "total_monthly_quota",
            "quota_aggregation": "max",
            "description": (
                "overage_exposure = net cost of usage beyond the included monthly "
                "allotment (total_monthly_quota, in AI credits), per user per month. "
                "Credits past the quota are found in date order and the crossing row "
                "is prorated. Rows with no quota value carry no overage exposure."
            ),
        },
    },
    "tokenomics": {
        "cost_per_million_token_columns": [
            "input",
            "output",
            "cache_read",
            "cache_write",
            "image_input",
            "image_output",
        ]
    },
    "labels": {"unallocated": "Unallocated", "blank": "(none)", "unknown_user": "(unknown)"},
    "app_client_labels": {},
}


def _deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    """Return a copy of base with override merged in recursively."""
    out = copy.deepcopy(base)
    for key, value in (override or {}).items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _deep_merge(out[key], value)
        else:
            out[key] = copy.deepcopy(value)
    return out


def load_config(path: str | Path | None = None, overrides: dict[str, Any] | None = None) -> dict[str, Any]:
    """Load configuration.

    Args:
        path: Optional YAML file. Keys present override DEFAULTS.
        overrides: Optional dict merged last (used by tests).

    Returns:
        The merged configuration dict.
    """
    cfg = copy.deepcopy(DEFAULTS)
    if path is not None:
        try:
            import yaml
        except ImportError as exc:
            raise ValueError(
                "--config needs PyYAML. Install it with: python -m pip install pyyaml, "
                "or run without --config to use the built-in defaults."
            ) from exc
        with open(path, encoding="utf-8") as fh:
            cfg = _deep_merge(cfg, yaml.safe_load(fh) or {})
    if overrides:
        cfg = _deep_merge(cfg, overrides)
    _validate(cfg)
    return cfg


def _validate(cfg: dict[str, Any]) -> None:
    """Raise ValueError on configuration values that cannot work."""
    fc = cfg["forecast"]
    if not 0 < float(fc["percentile"]) < 1:
        raise ValueError("forecast.percentile must be between 0 and 1")
    if fc["lookback_months"] is not None and int(fc["lookback_months"]) < 1:
        raise ValueError("forecast.lookback_months must be null or >= 1")
    if int(fc["horizon_months"]) < 1:
        raise ValueError("forecast.horizon_months must be >= 1")
    if fc["spike_ratio_basis"] not in ("baseline", "total"):
        raise ValueError("forecast.spike_ratio_basis must be 'baseline' or 'total'")
    if cfg["metrics"]["overage_exposure"]["method"] not in ("chronological", "proportional"):
        raise ValueError("metrics.overage_exposure.method must be 'chronological' or 'proportional'")
    ue = cfg["unit_economics"]
    if not isinstance(ue.get("substitutions") or {}, dict):
        raise ValueError("unit_economics.substitutions must be a mapping of model to cheaper model")
    shares = ue.get("shift_shares") or []
    if not shares or any(not 0 < float(x) <= 1 for x in shares):
        raise ValueError("unit_economics.shift_shares must be a non-empty list of values in (0, 1]")
