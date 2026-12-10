#!/usr/bin/env python3
# GENERATED FILE. Do not edit by hand.
# Built by build_standalone.py from copilot_finops.py and the finops/ package.
# Edit those files, then run: python build_standalone.py
"""GitHub Copilot FinOps and tokenomics report.

Produces a usage-based showback model and a 3-month spend forecast from the
GitHub Copilot AI usage report.

Usage:
    python copilot_finops.py --input usage.csv [--mapping mapping.csv]
        [--config config.yaml] [--as-of YYYY-MM-DD] [--output-dir output]
    python copilot_finops.py --source api --enterprise SLUG [--start YYYY-MM-DD]
        [--end YYYY-MM-DD] [--refresh] [--mapping mapping.csv] [...]

Outputs are written to <output-dir>/<run_date>/: copilot_finops_report.xlsx
(every table) and copilot_finops_report.pdf (summary readout, unit economics
and monthly visuals for every category).

Data sources:
    --source csv (default) reads the CSV given with --input.
    --source api pulls the enterprise usage report exports (detailed and
    ai_credit) from the GitHub REST API, takes AI consumption rows from
    ai_credit and every other row from detailed, writes the combined rows to
    input_data.csv next to the outputs, and runs the same report on that file.
    The token is read from the GITHUB_TOKEN environment variable (classic PAT
    of an enterprise owner or billing manager). For testing, the GITHUB_TOKEN
    variable near the top of this script can hold it instead. Raw downloads are cached under api.cache_dir; --refresh
    requests new exports. --start defaults to data_start_date and --end to the
    as-of date.

Standard usage interpretation:
    Standard usage is each user's daily spend capped at their own 85th
    percentile. Spend above that cap is treated as spike usage. The baseline
    forecast is built only from standard usage. Spike usage is shown as an
    upper band, not added to the baseline.

Assumptions (config key in brackets where one applies):
  1. Data start. Data starts 2026-06-01. Rows dated earlier are excluded by the
     date guard and counted in Data_Quality. [data_start_date]
  2. Billing model. All usage is native AI credit billing. quantity is AI
     credits; gross_amount and net_amount are dollars. aic_quantity and
     aic_gross_amount are ignored; a warning is logged if any are non-zero.
  3. Scope. Usage cost only. No seat or license cost is included.
  4. No adoption or delivery metrics. Those require the seats API and PR or
     commit data. Active billable users is a usage count (distinct users with
     usage rows in the month), not adoption.
  5. Actual cost. net_amount is actual cost for showback. gross_amount is kept
     for list-price views.
  6. Rate efficiency. rate_efficiency = net_amount / gross_amount, the share of
     list price actually paid. Null when gross_amount is 0. Group values are
     weighted: sum(net_amount) / sum(gross_amount). [metrics.rate_efficiency]
  7. Overage exposure. overage_exposure = net cost of usage beyond the
     included monthly allotment (total_monthly_quota, in AI credits), per user
     per month. The quota is the max value per user-month. Credits past the
     quota are found in date order and the crossing row is prorated. Rows with
     no quota value carry no overage exposure. [metrics.overage_exposure]
  8. Standard usage (P85). See the interpretation above. [forecast.percentile]
  9. P85 active days. Each user's percentile is computed over days with usage
     rows, not zero-filled calendar days. Users with fewer than
     min_active_days active days in the lookback are not capped.
     [forecast.min_active_days]
 10. Lookback. Caps and the trend fit use the most recent lookback_months
     complete months. Default is all complete months. [forecast.lookback_months]
 11. Forecast method. Build a daily per-user series of net cost; cap each
     user-day at the user's percentile; sum the baseline by month over
     complete months only. With at least min_months_for_trend complete months
     fit a linear trend, otherwise use a flat average run rate. Forecast the
     horizon_months calendar months after the last complete month.
     upper_band = baseline_forecast * (1 + mean monthly spike ratio, spike /
     baseline). lower_band = baseline_forecast * (1 - MAPE), where MAPE comes
     from refitting on all but the last complete month and predicting it,
     capped at mape_cap. Negative trends are floored at 0.
     [forecast.min_months_for_trend, forecast.horizon_months,
     forecast.spike_ratio_basis, forecast.mape_cap]
 12. Insufficient history. With only one complete month the MAPE is undefined
     and the lower band equals the baseline forecast. With no complete month
     no forecast is produced.
 13. Director forecast. Each Director baseline is forecast with the same
     method and months as the org, so the baselines add up to the org total.
     Org bands are allocated to Directors in proportion to baseline so bands
     reconcile exactly. Independent Director bands are shown for reference.
     Rounding differences are reported.
 14. Partial month. A month is complete when its last day is on or before the
     as-of date (default today). Partial months are shown in showback with
     complete_month = False, excluded from caps and fitting, and shown as
     actual to date next to their forecast. Rows dated after the as-of date
     are excluded. [--as-of]
 15. Organizational mapping. Department, Cost_Center_Clean and Director come
     from mapping.csv when given: a username rule wins over a cost_center_name
     rule. Without a match the input columns are used. Anything still blank is
     labeled Unallocated and reported on the PDF summary page and the
     Data_Quality sheet. Unallocated spend on the summary page is net cost
     where Director is Unallocated. [--mapping, labels.unallocated]
 16. Recomputed columns. Month, Rate Efficiency and Overage Exposure in the
     input are ignored and recomputed.
 17. Duplicates. Duplicate rows (date + user_id + model + sku + repository) are
     reported, not dropped.
 18. Cost per 1M tokens. Net cost divided by the sum of input, output,
     cache_read, cache_write, image_input and image_output tokens, times
     1,000,000. An input plus output only version is also shown.
     [tokenomics.cost_per_million_token_columns]
 19. Spend concentration. Top users are the ceiling of top_user_share times
     active billable users (minimum 1). Top repositories are the top_repos
     repositories by net cost. [concentration.top_user_share,
     concentration.top_repos]
 20. Spend drivers. Net spend = active users x tokens per user x AI credits per
     token x net cost per credit. Each month's change from the prior complete
     month is split by changing one factor at a time in that order: active
     users, usage volume per user, model mix and rate per credit. The four
     parts add up exactly to the change. With no users in one of the months the
     whole change is active users; with tokens missing, model mix is folded
     into usage volume; with prior credits missing, rate is folded into model
     mix.
 21. Cost per user distribution. Percentiles (P50, P75, P90, P99), mean and max
     of each active user's monthly net cost, by month and by Director. The PDF
     and the summary use complete months only.
 22. Quota utilization. Utilization = AI credits used / total_monthly_quota per
     user-month, with the quota collapsed as for overage exposure. Bands: under
     25%, 25% to 50%, 50% to 100%, over 100%; users with no quota are counted
     separately. A user-month counts under the Director with the most net spend
     that month. Unused included credits are valued at the average net cost per
     credit as an indicator of unused capacity, not a refund.
     [metrics.overage_exposure.quota_column]
 23. Model substitution savings. Savings = tokens x (model net cost per 1M
     tokens - target model net cost per 1M tokens) / 1,000,000 x share moved,
     for each shift share. Target cost per 1M tokens is taken over all complete
     months. Targets come from unit_economics.substitutions; when none are
     configured every model is compared with the cheapest model in the data
     with non-zero net cost, an illustrative upper bound. The summary uses the
     latest complete month and annualizes it by 12.
     [unit_economics.substitutions, unit_economics.shift_shares]
"""

from __future__ import annotations

import argparse
import logging
import sys
from datetime import date
from pathlib import Path

# ---------------------------------------------------------------------------
# TESTING ONLY: paste a token between the quotes to run --source api without
# setting the GITHUB_TOKEN environment variable. When filled in it is used
# instead of the environment variable, and a warning is logged (the token
# itself is never logged or written out). Set it back to "" after testing and
# never share, copy to a client, or commit the script with a token in it.
GITHUB_TOKEN = ""
# ---------------------------------------------------------------------------

# Check third-party packages before importing them so a fresh machine gets a
# clear install command instead of a traceback. PyYAML is only needed for --config.
_REQUIRED = {"pandas": "pandas", "numpy": "numpy", "matplotlib": "matplotlib", "openpyxl": "openpyxl"}
_missing = []
for _mod, _pkg in _REQUIRED.items():
    try:
        __import__(_mod)
    except ImportError:
        _missing.append(_pkg)
if _missing:
    sys.stderr.write(
        "Missing Python packages: " + ", ".join(_missing) + "\n"
        "Install them with:\n"
        "    python -m pip install pandas numpy matplotlib openpyxl pyyaml\n"
    )
    sys.exit(3)


# ============================================================================
# finops/config.py
# Configuration loading with defaults and a deep merge of an optional YAML file.
# ============================================================================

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
    "api": {
        "base_url": "https://api.github.com",
        "api_version": "2026-03-10",
        "enterprise": None,
        "report_types": ["detailed", "ai_credit"],
        "poll_timeout_s": 1800,
        "max_days_per_export": 31,
        "cache_dir": "cache",
        "ca_bundle": None,
        "reconcile_tolerance_usd": 1.0,
        "aliases": {
            "usage_at": "date",
            "usage_date": "date",
            "user": "username",
            "login": "username",
            "user_name": "username",
            "user_login": "username",
            "repository_name": "repository",
            "organization_name": "organization",
            "cost_center": "cost_center_name",
            "price_per_unit": "applied_cost_per_quantity",
            "unit_price": "applied_cost_per_quantity",
            "input_tokens": "input",
            "output_tokens": "output",
            "image_input_tokens": "image_input",
            "image_output_tokens": "image_output",
            "cache_read_tokens": "cache_read",
            "cache_write_tokens": "cache_write",
        },
    },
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
    api = cfg["api"]
    allowed = ("detailed", "ai_credit")
    if not api["report_types"] or any(t not in allowed for t in api["report_types"]):
        raise ValueError(
            "api.report_types must be a non-empty list of: detailed, ai_credit. summarized has no usernames and "
            "premium_request is covered by ai_credit, so neither can feed per-user showback."
        )
    if not 1 <= int(api["max_days_per_export"]) <= 31:
        raise ValueError("api.max_days_per_export must be between 1 and 31 (GitHub rejects longer detailed exports)")
    if float(api["poll_timeout_s"]) <= 0:
        raise ValueError("api.poll_timeout_s must be > 0")
    if not isinstance(api.get("aliases") or {}, dict):
        raise ValueError("api.aliases must be a mapping of GitHub header to input column")
    ue = cfg["unit_economics"]
    if not isinstance(ue.get("substitutions") or {}, dict):
        raise ValueError("unit_economics.substitutions must be a mapping of model to cheaper model")
    shares = ue.get("shift_shares") or []
    if not shares or any(not 0 < float(x) <= 1 for x in shares):
        raise ValueError("unit_economics.shift_shares must be a non-empty list of values in (0, 1]")


# ============================================================================
# finops/normalize.py
# Normalize raw Copilot usage rows into a typed, mapped, metric-ready frame.
# ============================================================================

import logging
import re
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Iterable

import numpy as np
import pandas as pd

log = logging.getLogger(__name__)

NUMERIC_COLUMNS: list[str] = [
    "quantity",
    "applied_cost_per_quantity",
    "gross_amount",
    "discount_amount",
    "net_amount",
    "total_monthly_quota",
    "aic_quantity",
    "aic_gross_amount",
    "input",
    "output",
    "image_input",
    "image_output",
    "cache_read",
    "cache_write",
]
TOKEN_COLUMNS: list[str] = ["input", "output", "image_input", "image_output", "cache_read", "cache_write"]
AMOUNT_COLUMNS: list[str] = ["quantity", "gross_amount", "net_amount"]
AIC_COLUMNS: list[str] = ["aic_quantity", "aic_gross_amount"]
TEXT_COLUMNS: list[str] = [
    "username",
    "user_id",
    "product",
    "sku",
    "model",
    "unit_type",
    "organization",
    "app_client_id",
    "repository",
    "cost_center_name",
]
ORG_FIELDS: list[str] = ["department", "cost_center_clean", "director"]
# Input columns that are recomputed and therefore dropped after header normalization.
RECOMPUTED_INPUT_COLUMNS: list[str] = ["month", "rate_efficiency", "overage_exposure"]
REQUIRED_COLUMNS: list[str] = ["date", "username", "net_amount", "gross_amount", "quantity"]


@dataclass
class NormalizeResult:
    """Normalized usage rows plus the counts collected along the way for Data_Quality."""

    df: pd.DataFrame
    stats: dict[str, Any] = field(default_factory=dict)
    excluded: pd.DataFrame = field(default_factory=pd.DataFrame)


def normalize_headers(columns: Iterable[Any]) -> list[str]:
    """Convert headers to snake_case and strip asterisks.

    Examples: "*Rate Efficiency" -> "rate_efficiency", "Cost_Center_Clean" ->
    "cost_center_clean", "netAmount" -> "net_amount".
    """
    out: list[str] = []
    for col in columns:
        s = str(col).strip().replace("*", "")
        s = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", s)
        s = re.sub(r"[^0-9a-zA-Z]+", "_", s).strip("_").lower()
        out.append(re.sub(r"_+", "_", s))
    return out


def safe_div(num: pd.Series | float, den: pd.Series | float) -> pd.Series | float:
    """Divide, returning NaN where the denominator is 0 or missing."""
    if isinstance(den, pd.Series):
        den = den.where(den != 0)
        return num / den
    if den is None or den == 0 or pd.isna(den):
        return np.nan
    return num / den


def _clean_text(s: pd.Series) -> pd.Series:
    """Strip whitespace and turn empty strings into NA."""
    s = s.astype("string").str.strip()
    return s.mask(s == "", pd.NA)


def normalize(
    raw: pd.DataFrame,
    cfg: dict[str, Any],
    as_of: date,
    mapping: pd.DataFrame | None = None,
) -> NormalizeResult:
    """Run every normalization step in order.

    Steps: headers, typing, date guard, as-of cutoff, month recompute, org
    mapping, rate efficiency, overage exposure.
    """
    labels = cfg["labels"]
    stats: dict[str, Any] = {"input_rows": len(raw)}
    df = raw.copy()
    df.columns = normalize_headers(df.columns)

    missing = [c for c in REQUIRED_COLUMNS if c not in df.columns]
    if missing:
        raise ValueError(f"Input is missing required columns: {missing}")
    optional_missing = [c for c in NUMERIC_COLUMNS + TEXT_COLUMNS if c not in df.columns]
    if optional_missing:
        log.warning("Input is missing columns, filled as blank or 0: %s", optional_missing)
    stats["missing_columns"] = optional_missing

    # Organizational columns from the input are kept only as a fallback source.
    for f in ORG_FIELDS:
        df[f"input_{f}"] = _clean_text(df[f]) if f in df.columns else pd.Series(pd.NA, index=df.index, dtype="string")
    df = df.drop(columns=[c for c in ORG_FIELDS + RECOMPUTED_INPUT_COLUMNS if c in df.columns])

    # Typing.
    parsed = pd.to_datetime(df["date"], errors="coerce", utc=True, format="mixed")
    df["date"] = parsed.dt.tz_localize(None).dt.normalize()
    null_counts: dict[str, int] = {}
    for col in NUMERIC_COLUMNS:
        if col not in df.columns:
            df[col] = np.nan
            continue
        text = df[col].astype("string").str.replace(r"[$,\s]", "", regex=True)
        df[col] = pd.to_numeric(text, errors="coerce").astype(float)
    for col in AMOUNT_COLUMNS:
        null_counts[col] = int(df[col].isna().sum())
    stats["null_amounts"] = null_counts
    stats["negative_amounts"] = {c: int((df[c] < 0).sum()) for c in AMOUNT_COLUMNS}
    for col in TOKEN_COLUMNS + AMOUNT_COLUMNS + ["discount_amount", "aic_quantity", "aic_gross_amount"]:
        df[col] = df[col].fillna(0.0)

    for col in TEXT_COLUMNS:
        df[col] = _clean_text(df[col]) if col in df.columns else pd.Series(pd.NA, index=df.index, dtype="string")
    df["username"] = df["username"].fillna(labels["unknown_user"])
    for col in ("product", "sku", "model", "repository", "app_client_id", "cost_center_name", "organization"):
        df[col] = df[col].fillna(labels["blank"])
    app_labels = {str(k): str(v) for k, v in (cfg.get("app_client_labels") or {}).items()}
    df["workload"] = df["app_client_id"].map(lambda v: app_labels.get(str(v), str(v))).astype("string")

    # aic_* columns are ignored, only checked.
    aic_nonzero = (df["aic_quantity"] != 0) | (df["aic_gross_amount"] != 0)
    stats["aic_nonzero_rows"] = int(aic_nonzero.sum())
    if stats["aic_nonzero_rows"]:
        log.warning(
            "%d rows have non-zero aic_quantity or aic_gross_amount. These columns are ignored.",
            stats["aic_nonzero_rows"],
        )

    # Date guard and as-of cutoff.
    start = pd.Timestamp(cfg["data_start_date"])
    as_of_ts = pd.Timestamp(as_of)
    bad_date = df["date"].isna()
    pre_start = df["date"] < start
    after_as_of = df["date"] > as_of_ts
    stats["invalid_date_rows"] = int(bad_date.sum())
    stats["pre_start_rows"] = int(pre_start.sum())
    stats["pre_start_min_date"] = df.loc[pre_start, "date"].min() if pre_start.any() else None
    stats["after_as_of_rows"] = int(after_as_of.sum())
    if stats["invalid_date_rows"]:
        log.warning("Excluded %d rows with an unparseable date", stats["invalid_date_rows"])
    if stats["pre_start_rows"]:
        log.warning(
            "Excluded %d rows dated before %s (date guard)", stats["pre_start_rows"], start.date()
        )
    if stats["after_as_of_rows"]:
        log.warning("Excluded %d rows dated after the as-of date %s", stats["after_as_of_rows"], as_of)
    drop = bad_date | pre_start | after_as_of
    excluded = df[drop].copy()
    excluded["exclusion_reason"] = np.select(
        [bad_date[drop], pre_start[drop]], ["invalid date", "before data start date"], "after as-of date"
    )
    df = df[~drop].copy()
    df["_row"] = np.arange(len(df))
    stats["rows_after_guard"] = len(df)

    # Month is always recomputed from date.
    df["month"] = df["date"].dt.strftime("%Y-%m")

    df = apply_org_mapping(df, mapping, cfg)
    df["rate_efficiency"] = safe_div(df["net_amount"], df["gross_amount"])
    df = compute_overage(df, cfg)
    return NormalizeResult(df=df.reset_index(drop=True), stats=stats, excluded=excluded)


def apply_org_mapping(df: pd.DataFrame, mapping: pd.DataFrame | None, cfg: dict[str, Any]) -> pd.DataFrame:
    """Set department, cost_center_clean and director for each row.

    Precedence per field: mapping user rule, mapping cost-center rule, input
    column, then the Unallocated label. mapping_source records where the
    director value came from.
    """
    unalloc = cfg["labels"]["unallocated"]
    df = df.copy()
    source = pd.Series("input", index=df.index, dtype="string")
    user_rules = cc_rules = None
    if mapping is not None:
        user_rules = mapping[mapping["username"].notna()].drop_duplicates("username", keep="last").set_index("username")
        cc_rules = (
            mapping[mapping["username"].isna() & mapping["cost_center_name"].notna()]
            .drop_duplicates("cost_center_name", keep="last")
            .set_index("cost_center_name")
        )
    for f in ORG_FIELDS:
        value = pd.Series(pd.NA, index=df.index, dtype="string")
        field_source = pd.Series(pd.NA, index=df.index, dtype="string")
        if user_rules is not None and len(user_rules):
            u = df["username"].map(user_rules[f]).astype("string")
            field_source = field_source.mask(u.notna() & value.isna(), "mapping_user")
            value = value.fillna(u)
        if cc_rules is not None and len(cc_rules):
            c = df["cost_center_name"].map(cc_rules[f]).astype("string")
            field_source = field_source.mask(c.notna() & value.isna(), "mapping_cost_center")
            value = value.fillna(c)
        inp = df[f"input_{f}"]
        field_source = field_source.mask(inp.notna() & value.isna(), "input")
        value = value.fillna(inp)
        field_source = field_source.fillna("unallocated")
        df[f] = value.fillna(unalloc)
        if f == "director":
            source = field_source
    df["mapping_source"] = source
    df["is_unallocated"] = (df[ORG_FIELDS] == unalloc).any(axis=1)
    return df


def compute_overage(df: pd.DataFrame, cfg: dict[str, Any]) -> pd.DataFrame:
    """Add overage_credits and overage_exposure (net dollars) per row.

    The quota is collapsed to one value per user per month (config
    quota_aggregation, default max). Chronological method: rows are consumed in
    date order and only credits past the quota count, with the crossing row
    prorated. Proportional method: the user-month overage share is applied to
    every row. Rows with no quota value carry no overage.
    """
    ocfg = cfg["metrics"]["overage_exposure"]
    qcol = ocfg["quota_column"]
    df = df.sort_values(["username", "month", "date", "_row"], kind="stable").copy()
    keys = [df["username"], df["month"]]
    quota = df.groupby(keys)[qcol].transform(ocfg["quota_aggregation"])
    qty = df["quantity"]
    if ocfg["method"] == "chronological":
        cum = qty.groupby(keys).cumsum()
        prev = cum - qty
        over = (cum - quota).clip(lower=0) - (prev - quota).clip(lower=0)
    else:
        total = qty.groupby(keys).transform("sum")
        over = qty * safe_div((total - quota).clip(lower=0), total)
    over = over.fillna(0.0).where(quota.notna(), 0.0)
    share = safe_div(over, qty).fillna(0.0)
    df["overage_credits"] = over
    df["overage_exposure"] = df["net_amount"] * share
    return df.sort_values("_row").reset_index(drop=True)


# ============================================================================
# finops/loaders.py
# Data sources for GitHub Copilot usage data and the optional organizational mapping.
#
# All usage loading goes through the DataSource interface. The GitHub REST API
# source lives in github_usage.py; it saves its combined rows as a CSV and reads
# them back through CsvSource, so the rest of the pipeline sees one input shape.
# ============================================================================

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


# ============================================================================
# finops/github_usage.py
# Pull billing usage from the GitHub enterprise usage report export API.
#
# Flow for each report type (default detailed and ai_credit) and date window:
#   1. Reuse the raw files in the cache folder unless --refresh is given.
#   2. Otherwise reuse a completed export with the same report type and window
#      from the export list (exports are kept for 31 days), or create one.
#   3. Poll the export until it completes, download every file and cache it.
#   4. Normalize each export to the report's input schema.
# Then AI consumption rows are taken from the ai_credit export and every other
# row from the detailed export, so AI credits are never counted twice, and the
# two exports are reconciled by month for the Data_Quality sheet.
#
# The token is read from the GITHUB_TOKEN environment variable only. It is sent
# only to the configured API host, never logged and never written to disk.
# ============================================================================

import gzip
import io
import json
import logging
import os
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any, Callable

import pandas as pd


log = logging.getLogger(__name__)

# Input schema the report reads. Department, Cost_Center_Clean and Director come
# from mapping.csv, and Month, Rate Efficiency and Overage Exposure are
# recomputed, so the loader does not produce them.
SCHEMA_COLUMNS: list[str] = [
    "date", "username", "user_id", "product", "sku", "model", "quantity", "unit_type",
    "applied_cost_per_quantity", "gross_amount", "discount_amount", "net_amount", "total_monthly_quota",
    "organization", "app_client_id", "repository", "cost_center_name", "aic_quantity", "aic_gross_amount",
    "input", "output", "image_input", "image_output", "cache_read", "cache_write",
]
SCHEMA_NUMERIC: list[str] = [c for c in SCHEMA_COLUMNS if c in NUMERIC_COLUMNS]
SUPPORTED_REPORT_TYPES = ("detailed", "ai_credit")
PENDING_STATUSES = ("processing", "queued", "pending")
COMPLETED_STATUS = "completed"
RETRY_STATUSES = (429, 500, 502, 503, 504)
EXPORT_RETENTION_DAYS = 31
POLL_START_S, POLL_CAP_S = 10.0, 60.0
MAX_RETRY_WAIT_S = 300.0
DATE_FALLBACK_FORMATS = ("%m/%d/%Y", "%m/%d/%Y %H:%M", "%m/%d/%Y %H:%M:%S", "%m/%d/%y")
ROLE_MESSAGE = (
    "The GITHUB_TOKEN user must be an enterprise owner (admin) or billing manager of the enterprise. "
    "A classic personal access token is expected."
)


class GitHubApiError(RuntimeError):
    """A GitHub API call failed in a way retrying will not fix."""

    def __init__(self, message: str, status: int | None = None) -> None:
        super().__init__(message)
        self.status = status


class GitHubAuthError(GitHubApiError):
    """401 or 403 from the API."""


class ExportFailedError(GitHubApiError):
    """The export finished with a status other than completed."""


class ExportTimeoutError(GitHubApiError):
    """The export did not complete within poll_timeout_s."""


# ---------------------------------------------------------------- HTTP transport

@dataclass
class HttpResponse:
    status: int
    headers: dict[str, str]
    body: bytes


class _TransientNetworkError(Exception):
    """Connection reset, DNS failure or socket timeout. Retried like a 5xx."""


class _StripAuthOnHostChange(urllib.request.HTTPRedirectHandler):
    """Drop the Authorization header when a redirect leaves the original host.

    urllib's default handler forwards every header on redirect, which would send
    the token to a storage host if a download redirects there.
    """

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # type: ignore[no-untyped-def]
        new = super().redirect_request(req, fp, code, msg, headers, newurl)
        if new is not None and urllib.parse.urlsplit(newurl).netloc != urllib.parse.urlsplit(req.full_url).netloc:
            for key in [k for k in new.headers if k.lower() == "authorization"]:
                del new.headers[key]
            new.unredirected_hdrs.pop("Authorization", None)
        return new


Transport = Callable[[str, str, dict[str, str], "bytes | None", float], HttpResponse]

CERT_MESSAGE = (
    "HTTPS certificate verification failed for {host}: {reason}. This usually means a corporate proxy "
    "(for example Zscaler) re-signs HTTPS traffic with a company root certificate that Python does not trust. "
    "Fix it one of two ways, without turning verification off: (1) python -m pip install truststore, so Python "
    "uses the Windows or macOS certificate store; or (2) save the company root certificate as a PEM file and pass "
    "--ca-bundle path\\to\\root.pem (or set api.ca_bundle in config, or the SSL_CERT_FILE environment variable)."
)


def ssl_context(ca_bundle: str | None = None) -> ssl.SSLContext:
    """HTTPS verification context. Verification is never disabled.

    Order: an explicit CA bundle (api.ca_bundle, --ca-bundle, SSL_CERT_FILE or
    REQUESTS_CA_BUNDLE) added to the default trust store; else the operating
    system store through the optional truststore package; else Python's default.
    """
    bundle = ca_bundle or os.environ.get("SSL_CERT_FILE") or os.environ.get("REQUESTS_CA_BUNDLE")
    if bundle:
        path = Path(bundle).expanduser()
        if not path.is_file():
            raise ValueError(f"CA bundle not found: {path}")
        ctx = ssl.create_default_context()
        try:
            ctx.load_verify_locations(cafile=str(path))
        except ssl.SSLError as exc:
            raise ValueError(f"CA bundle {path} is not a PEM certificate file: {exc}") from None
        log.info("Verifying HTTPS with the default trust store plus %s", path)
        return ctx
    try:
        import truststore  # optional: verifies with the OS certificate store, as browsers do
    except ImportError:
        return ssl.create_default_context()
    log.info("Verifying HTTPS with the operating system certificate store (truststore)")
    return truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)


def _is_cert_error(exc: BaseException) -> bool:
    reason = getattr(exc, "reason", exc)
    return isinstance(reason, ssl.SSLCertVerificationError) or "CERTIFICATE_VERIFY_FAILED" in str(reason)


def make_urllib_transport(ca_bundle: str | None = None) -> Transport:
    """Standard-library HTTP transport. HTTP error statuses are returned, not raised.

    Certificate failures raise GitHubApiError at once: retrying cannot fix them.
    """
    opener = urllib.request.build_opener(_StripAuthOnHostChange,
                                         urllib.request.HTTPSHandler(context=ssl_context(ca_bundle)))

    def transport(method: str, url: str, headers: dict[str, str], body: bytes | None, timeout: float) -> HttpResponse:
        req = urllib.request.Request(url, data=body, method=method, headers=headers)
        try:
            with opener.open(req, timeout=timeout) as resp:
                return HttpResponse(resp.status, {k.lower(): v for k, v in resp.headers.items()}, resp.read())
        except urllib.error.HTTPError as exc:
            hdrs = {k.lower(): v for k, v in (exc.headers.items() if exc.headers else [])}
            return HttpResponse(exc.code, hdrs, exc.read() or b"")
        except (urllib.error.URLError, ssl.SSLError, TimeoutError, ConnectionError) as exc:
            if _is_cert_error(exc):
                reason = getattr(exc, "reason", exc)
                raise GitHubApiError(CERT_MESSAGE.format(host=urllib.parse.urlsplit(url).netloc,
                                                         reason=getattr(reason, "verify_message", None) or reason)
                                     ) from None
            raise _TransientNetworkError(type(exc).__name__ + ": " + str(getattr(exc, "reason", exc))) from None

    return transport


def urllib_transport(method: str, url: str, headers: dict[str, str], body: bytes | None, timeout: float) -> HttpResponse:
    """Transport with the default trust settings, built on first use."""
    global _DEFAULT_TRANSPORT
    if _DEFAULT_TRANSPORT is None:
        _DEFAULT_TRANSPORT = make_urllib_transport()
    return _DEFAULT_TRANSPORT(method, url, headers, body, timeout)


_DEFAULT_TRANSPORT: Transport | None = None


def _api_message(body: bytes) -> str:
    try:
        data = json.loads(body.decode("utf-8"))
        return str(data.get("message", ""))[:300] if isinstance(data, dict) else ""
    except (ValueError, UnicodeDecodeError):
        return ""


# ---------------------------------------------------------------- API client

class GitHubBillingClient:
    """Enterprise billing usage report exports: create, list, get, poll and download."""

    def __init__(self, base_url: str, api_version: str, enterprise: str, token: str,
                 transport: Transport = urllib_transport, sleep: Callable[[float], None] = time.sleep,
                 clock: Callable[[], float] = time.monotonic, max_retries: int = 3,
                 request_timeout_s: float = 120.0) -> None:
        self.base_url = base_url.rstrip("/")
        self.api_host = urllib.parse.urlsplit(self.base_url).netloc
        self.api_version = api_version
        self.enterprise = enterprise
        self._token = token
        self.transport = transport
        self.sleep = sleep
        self.clock = clock
        self.max_retries = max_retries
        self.request_timeout_s = request_timeout_s

    def __repr__(self) -> str:  # never show the token
        return f"GitHubBillingClient(base_url={self.base_url!r}, enterprise={self.enterprise!r})"

    @property
    def _reports_path(self) -> str:
        return f"/enterprises/{urllib.parse.quote(self.enterprise, safe='')}/settings/billing/reports"

    def _headers(self, url: str, has_body: bool) -> dict[str, str]:
        if urllib.parse.urlsplit(url).netloc != self.api_host:
            # Download links on another host (signed storage URLs) get no GitHub headers and never the token.
            return {"User-Agent": "copilot-finops-report"}
        h = {
            "Accept": "application/vnd.github+json",
            "Authorization": f"Bearer {self._token}",
            "X-GitHub-Api-Version": self.api_version,
            "User-Agent": "copilot-finops-report",
        }
        if has_body:
            h["Content-Type"] = "application/json"
        return h

    def _retry_wait(self, resp: HttpResponse | None, attempt: int) -> float:
        if resp is not None:
            ra = resp.headers.get("retry-after")
            if ra:
                try:
                    return min(max(float(ra), 0.0), MAX_RETRY_WAIT_S)
                except ValueError:
                    try:
                        when = parsedate_to_datetime(ra)
                        return min(max((when - datetime.now(timezone.utc)).total_seconds(), 0.0), MAX_RETRY_WAIT_S)
                    except (TypeError, ValueError):
                        pass
            reset = resp.headers.get("x-ratelimit-reset")
            if resp.headers.get("x-ratelimit-remaining") == "0" and reset and reset.isdigit():
                return min(max(int(reset) - time.time(), 0.0) + 1, MAX_RETRY_WAIT_S)
        return float(2 ** (attempt + 1))

    def request(self, method: str, path_or_url: str, payload: dict[str, Any] | None = None) -> HttpResponse:
        """Call the API with retries on 429, 5xx and network errors (up to max_retries, honoring Retry-After)."""
        url = path_or_url if path_or_url.startswith("http") else self.base_url + path_or_url
        what = path_or_url if not path_or_url.startswith("http") else f"download from {urllib.parse.urlsplit(url).netloc}"
        body = json.dumps(payload).encode("utf-8") if payload is not None else None
        for attempt in range(self.max_retries + 1):
            try:
                resp = self.transport(method, url, self._headers(url, body is not None), body, self.request_timeout_s)
            except _TransientNetworkError as exc:
                if attempt >= self.max_retries:
                    raise GitHubApiError(f"{method} {what} failed after {attempt + 1} attempts: {exc}") from None
                wait = self._retry_wait(None, attempt)
                log.warning("%s %s: %s. Retrying in %.0fs", method, what, exc, wait)
                self.sleep(wait)
                continue
            rate_limited_403 = resp.status == 403 and (
                "retry-after" in resp.headers or resp.headers.get("x-ratelimit-remaining") == "0")
            if resp.status in RETRY_STATUSES or rate_limited_403:
                if attempt >= self.max_retries:
                    raise GitHubApiError(f"{method} {what} failed with HTTP {resp.status} after {attempt + 1} "
                                         f"attempts. {_api_message(resp.body)}".strip())
                wait = self._retry_wait(resp, attempt)
                log.warning("%s %s returned HTTP %d. Retrying in %.0fs", method, what, resp.status, wait)
                self.sleep(wait)
                continue
            if resp.status in (401, 403):
                raise GitHubAuthError(f"{method} {what} returned HTTP {resp.status} "
                                      f"({_api_message(resp.body) or 'not authorized'}). {ROLE_MESSAGE}")
            if resp.status >= 400:
                raise GitHubApiError(f"{method} {what} failed with HTTP {resp.status}. {_api_message(resp.body)}".strip(),
                                     status=resp.status)
            return resp
        raise GitHubApiError(f"{method} {what} failed")  # not reached

    def _json(self, resp: HttpResponse) -> Any:
        try:
            return json.loads(resp.body.decode("utf-8")) if resp.body else {}
        except (ValueError, UnicodeDecodeError) as exc:
            raise GitHubApiError(f"Expected JSON from the API, got {len(resp.body)} bytes that do not parse") from exc

    def create_export(self, report_type: str, start: str, end: str) -> dict[str, Any]:
        resp = self.request("POST", self._reports_path, {"report_type": report_type, "start_date": start, "end_date": end})
        data = self._json(resp)
        if not export_id(data):
            raise GitHubApiError(f"Export request for {report_type} returned HTTP {resp.status} with no export id")
        return data

    def get_export(self, report_id: str) -> dict[str, Any]:
        data = self._json(self.request("GET", f"{self._reports_path}/{urllib.parse.quote(report_id, safe='')}"))
        return data if isinstance(data, dict) else {}

    def list_exports(self) -> list[dict[str, Any]]:
        data = self._json(self.request("GET", self._reports_path))
        # The spec does not fix the list shape: accept a bare list or the first list inside an object.
        if isinstance(data, list):
            return [d for d in data if isinstance(d, dict)]
        if isinstance(data, dict):
            for key in ("reports", "exports", "items", "data"):
                if isinstance(data.get(key), list):
                    return [d for d in data[key] if isinstance(d, dict)]
            for v in data.values():
                if isinstance(v, list):
                    return [d for d in v if isinstance(d, dict)]
        return []

    def find_reusable(self, report_type: str, start: str, end: str) -> dict[str, Any] | None:
        """Export with the same report type and window: the newest completed one inside retention, else the
        newest one still in progress (for example left running by an earlier run)."""
        cutoff = datetime.now(timezone.utc) - timedelta(days=EXPORT_RETENTION_DAYS)
        best: dict[str, tuple[datetime, dict[str, Any]]] = {}
        for item in self.list_exports():
            if str(item.get("report_type", "")).lower() != report_type or not export_id(item):
                continue
            if str(item.get("start_date", ""))[:10] != start or str(item.get("end_date", ""))[:10] != end:
                continue
            status = str(item.get("status", "")).lower()
            kind = "done" if status == COMPLETED_STATUS else "running" if status in PENDING_STATUSES else None
            created = _parse_ts(item.get("created_at"))
            if kind is None or (created is not None and created < cutoff):
                continue
            key = created or datetime.min.replace(tzinfo=timezone.utc)
            if kind not in best or key > best[kind][0]:
                best[kind] = (key, item)
        for kind in ("done", "running"):
            if kind in best:
                return best[kind][1]
        return None

    def running_export(self) -> dict[str, Any] | None:
        """Any export of the enterprise still in progress."""
        for item in self.list_exports():
            if str(item.get("status", "")).lower() in PENDING_STATUSES and export_id(item):
                return item
        return None

    def create_export_when_free(self, report_type: str, start: str, end: str, timeout_s: float) -> dict[str, Any]:
        """Create an export, first waiting for any other export in progress.

        The API allows one usage report export in progress per enterprise and
        answers 409 "A usage report export is already in progress" otherwise
        (not in the spec). The wait is bounded by timeout_s.
        """
        deadline = self.clock() + timeout_s
        delay = POLL_START_S
        while True:
            try:
                return self.create_export(report_type, start, end)
            except GitHubApiError as exc:
                if exc.status != 409:
                    raise
            remaining = deadline - self.clock()
            if remaining <= 0:
                raise ExportTimeoutError(f"Another usage report export kept the enterprise busy for {timeout_s:.0f}s, "
                                         f"so the {report_type} export for {start} to {end} was not requested. "
                                         "Rerun later; finished months are cached.")
            other = self.running_export()
            if other is not None:
                log.info("Export %s (%s, %s to %s) is already in progress; GitHub runs one at a time. Waiting for it.",
                         export_id(other), other.get("report_type"), str(other.get("start_date", ""))[:10],
                         str(other.get("end_date", ""))[:10])
                try:
                    self.wait_for_export(export_id(other), remaining)
                except ExportFailedError:
                    pass  # someone else's failed export frees the slot just the same
            else:
                wait = min(delay, remaining)
                log.info("Another export is in progress. Trying again in %.0fs", wait)
                self.sleep(wait)
                delay = min(delay * 2, POLL_CAP_S)

    def wait_for_export(self, report_id: str, timeout_s: float) -> dict[str, Any]:
        """Poll until completed. Backoff starts at 10s, doubles, caps at 60s; any other status fails."""
        deadline = self.clock() + timeout_s
        delay = POLL_START_S
        while True:
            info = self.get_export(report_id)
            status = str(info.get("status", "")).lower()
            if status == COMPLETED_STATUS:
                return info
            if status not in PENDING_STATUSES:
                raise ExportFailedError(f"Export {report_id} ended with status '{status or 'missing'}'. "
                                        "Request a new export with --refresh.")
            remaining = deadline - self.clock()
            if remaining <= 0:
                raise ExportTimeoutError(f"Export {report_id} still '{status}' after {timeout_s:.0f}s. "
                                         "Raise api.poll_timeout_s or rerun later; the export is reused when it completes.")
            wait = min(delay, remaining)
            log.info("Export %s is %s. Checking again in %.0fs", report_id, status, wait)
            self.sleep(wait)
            delay = min(delay * 2, POLL_CAP_S)

    def download(self, url: str) -> bytes:
        return self.request("GET", url).body


def export_id(info: dict[str, Any]) -> str:
    for key in ("id", "report_id", "export_id"):
        if info.get(key):
            return str(info[key])
    return ""


def download_urls(info: dict[str, Any]) -> list[str]:
    urls = info.get("download_urls") or []
    if isinstance(urls, str):
        urls = [urls]
    out = []
    for u in urls:
        if isinstance(u, dict):  # tolerate [{"url": ...}] as well as plain strings
            u = u.get("url") or u.get("download_url")
        if u:
            out.append(str(u))
    return out


def _parse_ts(v: Any) -> datetime | None:
    if not v:
        return None
    ts = pd.to_datetime(str(v), utc=True, errors="coerce")
    return None if pd.isna(ts) else ts.to_pydatetime()


# ---------------------------------------------------------------- downloads and cache

def decode_download(data: bytes, name: str = "download") -> list[tuple[str, bytes]]:
    """Split a download into CSV payloads by magic bytes: gzip, zip (any members) or plain CSV."""
    if data[:2] == b"\x1f\x8b":
        return decode_download(gzip.decompress(data), name.removesuffix(".gz"))
    if data[:4] in (b"PK\x03\x04", b"PK\x05\x06"):
        out: list[tuple[str, bytes]] = []
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            for info in zf.infolist():
                if info.is_dir() or info.filename.startswith("__MACOSX/"):
                    continue
                out += decode_download(zf.read(info), info.filename)
        return out
    return [(name, data)]


def read_csv_bytes(data: bytes) -> pd.DataFrame:
    """Read one CSV payload with every column as text."""
    if not data.strip():
        return pd.DataFrame()
    return pd.read_csv(io.BytesIO(data), dtype=str, keep_default_na=False, na_values=[""], encoding="utf-8-sig")


def _ext(data: bytes) -> str:
    return ".csv.gz" if data[:2] == b"\x1f\x8b" else ".zip" if data[:2] == b"PK" else ".csv"


def export_windows(start: str, end: str, max_days: int = 31) -> list[tuple[str, str]]:
    """Split start..end (inclusive) into calendar-month windows of at most max_days days.

    The API rejects detailed exports longer than 31 days ("Date range exceeds
    maximum of 31 days for detailed reports"), which the spec did not mention.
    """
    out: list[tuple[str, str]] = []
    lo, hi = pd.Timestamp(start), pd.Timestamp(end)
    while lo <= hi:
        month_end = min((lo + pd.offsets.MonthEnd(0)).normalize(), hi)
        piece_end = min(month_end, lo + pd.Timedelta(days=max_days - 1))
        out.append((lo.strftime("%Y-%m-%d"), piece_end.strftime("%Y-%m-%d")))
        lo = piece_end + pd.Timedelta(days=1)
    return out


@dataclass
class ExportPull:
    """One export (one report type and window): identity, where it came from, and its raw rows."""

    report_type: str
    start: str
    end: str
    export_id: str
    created_at: str
    origin: str  # "cache", "reused export" or "new export"
    frame: pd.DataFrame
    files: int = 0


def cache_folder(cache_dir: Path, report_type: str, start: str, end: str) -> Path:
    return Path(cache_dir) / f"{report_type}_{start}_{end}"


def _load_cache(folder: Path) -> tuple[dict[str, Any], list[bytes]] | None:
    meta_path = folder / "export.json"
    if not meta_path.exists():
        return None
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    files = [folder / f for f in meta.get("files", [])]
    if not files or not all(f.exists() for f in files):
        return None
    return meta, [f.read_bytes() for f in files]


def _save_cache(folder: Path, meta: dict[str, Any], blobs: list[bytes]) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    for old in folder.glob("part-*"):
        old.unlink()
    names = []
    for i, blob in enumerate(blobs, start=1):
        name = f"part-{i:03d}{_ext(blob)}"
        (folder / name).write_bytes(blob)
        names.append(name)
    # Only identifiers go in the metadata: no token and no signed download URLs.
    (folder / "export.json").write_text(json.dumps({**meta, "files": names}, indent=2), encoding="utf-8")


def _frames_from_blobs(blobs: list[bytes]) -> pd.DataFrame:
    frames = [read_csv_bytes(payload) for blob in blobs for _name, payload in decode_download(blob)]
    frames = [f for f in frames if len(f.columns)]
    return pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()


def _cached_pull(folder: Path, report_type: str, start: str, end: str) -> ExportPull | None:
    cached = _load_cache(folder)
    if cached is None:
        return None
    meta, blobs = cached
    log.info("Using cached %s export %s (%s to %s)", report_type, meta.get("export_id"), start, end)
    return ExportPull(report_type, start, end, str(meta.get("export_id", "")), str(meta.get("created_at", "")),
                      "cache", _frames_from_blobs(blobs), len(blobs))


def fetch_exports(get_client: Callable[[], GitHubBillingClient], report_types: list[str], start: str, end: str,
                  cache_dir: Path, refresh: bool, timeout_s: float, max_days: int = 31,
                  clock: Callable[[], float] = time.monotonic) -> dict[str, list[ExportPull]]:
    """Every export for every report type and window, from the cache, a reusable export or a new export.

    GitHub runs one usage report export at a time per enterprise, so exports
    are requested, waited for and downloaded one after another. Each download
    is cached as soon as it lands, so a rerun resumes where a failed run
    stopped. poll_timeout_s bounds the wait for each export.
    """
    windows = export_windows(start, end, max_days)
    todo = [(rt, lo, hi) for rt in report_types for lo, hi in windows]
    done: dict[tuple[str, str, str], ExportPull] = {}
    for i, (rt, lo, hi) in enumerate(todo, start=1):
        folder = cache_folder(cache_dir, rt, lo, hi)
        cached = None if refresh else _cached_pull(folder, rt, lo, hi)
        if cached is not None:
            done[(rt, lo, hi)] = cached
            continue
        client = get_client()
        info = None if refresh else client.find_reusable(rt, lo, hi)
        origin = "reused export"
        if info is not None:
            log.info("[%d/%d] Reusing %s %s export %s (%s to %s)", i, len(todo), str(info.get("status", "")).lower(),
                     rt, export_id(info), lo, hi)
        else:
            origin = "new export"
            info = client.create_export_when_free(rt, lo, hi, timeout_s)
            log.info("[%d/%d] Requested %s export %s for %s to %s", i, len(todo), rt, export_id(info), lo, hi)
        ready = str(info.get("status", "")).lower() == COMPLETED_STATUS
        if not (ready and download_urls(info)):
            info = client.get_export(export_id(info)) if ready else client.wait_for_export(export_id(info), timeout_s)
        urls = download_urls(info)
        if not urls:
            raise GitHubApiError(f"{rt} export {export_id(info)} ({lo} to {hi}) completed with no download_urls")
        blobs = [client.download(u) for u in urls]
        meta = {"report_type": rt, "start_date": lo, "end_date": hi, "export_id": export_id(info),
                "created_at": str(info.get("created_at", "")), "status": str(info.get("status", "")),
                "downloaded_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}
        _save_cache(folder, meta, blobs)
        log.info("[%d/%d] Downloaded %d file(s) for %s export %s (%s to %s)", i, len(todo), len(blobs), rt,
                 meta["export_id"], lo, hi)
        done[(rt, lo, hi)] = ExportPull(rt, lo, hi, meta["export_id"], meta["created_at"], origin,
                                        _frames_from_blobs(blobs), len(blobs))
    return {rt: [done[(rt, lo, hi)] for lo, hi in windows] for rt in report_types}


# ---------------------------------------------------------------- normalization

def snake(name: Any) -> str:
    """snake_case a header or value: camelCase and spaces both become underscores."""
    return normalize_headers([name])[0]


def is_ai_sku(sku: pd.Series) -> pd.Series:
    """True for AI consumption SKUs: 'copilot_ai_credit', 'Copilot AI Credits', premium requests."""
    s = sku.fillna("").astype(str).map(snake)
    return s.str.contains("ai_credit", regex=False) | s.str.contains("premium_request", regex=False)


def parse_dates(values: pd.Series) -> tuple[pd.Series, pd.Series]:
    """Parse ISO dates, ISO timestamps (Z or offset) and M/D/YYYY to YYYY-MM-DD in UTC.

    Returns (parsed strings with NA where parsing failed, mask of non-blank values that failed).
    """
    s = values.astype("string").str.strip()
    s = s.mask(s == "", pd.NA)
    parsed = pd.to_datetime(s, format="ISO8601", utc=True, errors="coerce")
    for fmt in DATE_FALLBACK_FORMATS:
        todo = parsed.isna() & s.notna()
        if not todo.any():
            break
        parsed.loc[todo] = pd.to_datetime(s[todo], format=fmt, utc=True, errors="coerce")
    out = parsed.dt.strftime("%Y-%m-%d").astype("string")
    failed = parsed.isna() & s.notna()
    return out, failed


@dataclass
class NormalizedExport:
    report_type: str
    frame: pd.DataFrame
    unmapped: dict[str, int] = field(default_factory=dict)  # source column -> non-blank values
    filled_blank: list[str] = field(default_factory=list)
    date_failures: int = 0
    date_samples: list[str] = field(default_factory=list)
    numeric_coerced: dict[str, int] = field(default_factory=dict)


def _target(col: str, aliases: dict[str, str]) -> str | None:
    if col in SCHEMA_COLUMNS:
        return col
    if col in aliases:
        return aliases[col]
    if col.endswith("_tokens") and col[: -len("_tokens")] in TOKEN_COLUMNS:
        return col[: -len("_tokens")]
    return None


def normalize_export(raw: pd.DataFrame, report_type: str, aliases: dict[str, str]) -> NormalizedExport:
    """Map one export's columns onto the input schema, parse dates and cast numbers."""
    alias_map = {snake(k): snake(v) for k, v in (aliases or {}).items()}
    df = raw.copy()
    df.columns = normalize_headers(df.columns)
    out = pd.DataFrame(index=df.index)
    unmapped: dict[str, int] = {}
    for pos, col in enumerate(df.columns):
        values = df.iloc[:, pos].astype("string").str.strip()
        values = values.mask(values == "", pd.NA)
        tgt = _target(col, alias_map)
        if tgt is None or tgt not in SCHEMA_COLUMNS:
            unmapped[col] = unmapped.get(col, 0) + int(values.notna().sum())
            continue
        # Several source headers can map to one schema column (renamed between export versions): fill gaps in order.
        out[tgt] = values if tgt not in out else out[tgt].fillna(values)
    filled = [c for c in SCHEMA_COLUMNS if c not in out.columns]
    for c in filled:
        out[c] = pd.Series(pd.NA, index=out.index, dtype="string")
    out = out[SCHEMA_COLUMNS]
    if unmapped:
        log.warning("%s export: %d column(s) map to no input column and are not used: %s", report_type, len(unmapped),
                    ", ".join(sorted(unmapped)))
    if filled:
        log.warning("%s export: %d input column(s) missing, added blank: %s", report_type, len(filled), ", ".join(filled))

    dates, failed = parse_dates(out["date"])
    samples = sorted(set(out.loc[failed, "date"].astype(str)))[:5]
    if failed.any():
        log.warning("%s export: %d date value(s) could not be parsed, for example: %s", report_type, int(failed.sum()),
                    ", ".join(samples))
        dates = dates.fillna(out["date"])  # keep the raw text so the report counts these rows as invalid date
    out["date"] = dates

    coerced: dict[str, int] = {}
    for col in SCHEMA_NUMERIC:
        text = out[col].str.replace(r"[$,\s]", "", regex=True)
        num = pd.to_numeric(text, errors="coerce")
        bad = int((num.isna() & out[col].notna()).sum())
        if bad:
            coerced[col] = bad
            log.warning("%s export: %d non-numeric %s value(s) set to null", report_type, bad, col)
        out[col] = num
    return NormalizedExport(report_type, out, unmapped, filled, int(failed.sum()), samples, coerced)


# ---------------------------------------------------------------- combine and reconcile

def combine(exports: dict[str, NormalizedExport]) -> tuple[pd.DataFrame, pd.DataFrame]:
    """AI consumption rows from the ai_credit export, every other row from detailed. Returns (rows, rows by source)."""
    parts, rows = [], []
    det, ai = exports.get("detailed"), exports.get("ai_credit")
    if det is not None:
        det_ai = is_ai_sku(det.frame["sku"])
        keep = ~det_ai if ai is not None else pd.Series(True, index=det.frame.index)
        parts.append(det.frame[keep])
        rows.append({"report_type": "detailed", "rows_in_export": len(det.frame), "rows_used": int(keep.sum()),
                     "rows_not_used": int((~keep).sum()),
                     "note": "AI consumption rows not used; taken from the ai_credit export" if ai is not None
                     else "ai_credit not pulled; AI rows taken from detailed"})
    if ai is not None:
        sku = ai.frame["sku"]
        keep = is_ai_sku(sku) | sku.isna()
        parts.append(ai.frame[keep])
        rows.append({"report_type": "ai_credit", "rows_in_export": len(ai.frame), "rows_used": int(keep.sum()),
                     "rows_not_used": int((~keep).sum()),
                     "note": "non-AI SKU rows not used; taken from the detailed export" if (~keep).any() else ""})
        if (~keep).any():
            log.warning("ai_credit export: %d row(s) with a non-AI SKU not used", int((~keep).sum()))
    combined = pd.concat(parts, ignore_index=True) if parts else pd.DataFrame(columns=SCHEMA_COLUMNS)
    rows.append({"report_type": "combined input", "rows_in_export": None, "rows_used": len(combined),
                 "rows_not_used": None, "note": "written to input_data.csv"})
    return combined, pd.DataFrame(rows)


def reconcile_ai(det: pd.DataFrame, ai: pd.DataFrame, tolerance_usd: float) -> pd.DataFrame:
    """Monthly net_amount of AI consumption rows in the detailed export vs the ai_credit export."""
    def monthly(df: pd.DataFrame, mask: pd.Series) -> pd.Series:
        sub = df[mask]
        month = sub["date"].astype("string").str.slice(0, 7).fillna("(invalid date)")
        month = month.where(month.str.match(r"^\d{4}-\d{2}$"), "(invalid date)")
        return sub["net_amount"].fillna(0.0).groupby(month).sum()

    d = monthly(det, is_ai_sku(det["sku"]))
    a = monthly(ai, is_ai_sku(ai["sku"]) | ai["sku"].isna())
    months = sorted(set(d.index) | set(a.index))
    out = pd.DataFrame({"month": months,
                        "detailed_ai_net_amount": [float(d.get(m, 0.0)) for m in months],
                        "ai_credit_net_amount": [float(a.get(m, 0.0)) for m in months]})
    out["difference_usd"] = (out["ai_credit_net_amount"] - out["detailed_ai_net_amount"]).round(2) + 0.0
    out["within_tolerance"] = out["difference_usd"].abs() <= tolerance_usd
    for _, r in out[~out["within_tolerance"]].iterrows():
        log.warning("AI reconciliation %s: detailed $%.2f vs ai_credit $%.2f (difference $%.2f, tolerance $%.2f)",
                    r["month"], r["detailed_ai_net_amount"], r["ai_credit_net_amount"], r["difference_usd"],
                    tolerance_usd)
    return out


# ---------------------------------------------------------------- entry points

class ApiExportSource(CsvSource):
    """The combined API rows saved as input_data.csv, read exactly like a CSV export."""

    def __init__(self, path: str | Path, label: str) -> None:
        super().__init__(path)
        self.label = label

    def describe(self) -> str:
        return self.label


@dataclass
class ApiPull:
    frame: pd.DataFrame
    quality: dict[str, pd.DataFrame]
    label: str


def get_token(override: str | None = None) -> str:
    """The token to use: override (the script's GITHUB_TOKEN variable) when given, else the environment."""
    token = (override or "").strip()
    if token:
        log.warning("Using the token from the GITHUB_TOKEN variable in the script, not the environment. "
                    "Clear it after testing and never share or commit the script with it filled in.")
        return token
    token = os.environ.get("GITHUB_TOKEN", "").strip()
    if not token:
        near = [k for k in os.environ if "GITHUB" in k.upper() and k != "GITHUB_TOKEN"]
        hint = f" Found similar variable name(s): {', '.join(repr(k) for k in near)}." if near else ""
        raise GitHubAuthError("GITHUB_TOKEN is not set in this process." + hint + " PowerShell: "
                              "$env:GITHUB_TOKEN = \"...\"  cmd: set GITHUB_TOKEN=...  bash: export GITHUB_TOKEN=... "
                              "Set it in the same window you run the script from. "
                              + ROLE_MESSAGE)
    return token


def fetch_usage(cfg: dict[str, Any], enterprise: str | None, start: str, end: str, refresh: bool = False,
                cache_dir: str | Path | None = None, transport: Transport | None = None,
                sleep: Callable[[float], None] = time.sleep, clock: Callable[[], float] = time.monotonic,
                token: str | None = None) -> ApiPull:
    """Pull, normalize and combine the configured exports for start..end (inclusive).

    token overrides the GITHUB_TOKEN environment variable (for testing only).
    """
    api = cfg["api"]
    enterprise = enterprise or api.get("enterprise")
    if not enterprise:
        raise ValueError("--source api needs an enterprise: pass --enterprise or set api.enterprise in config")
    if start > end:
        raise ValueError(f"--start {start} is after --end {end}")
    folder = Path(cache_dir or api["cache_dir"])
    client: GitHubBillingClient | None = None
    http: Transport | None = transport

    def get_client() -> GitHubBillingClient:
        nonlocal client, http
        if client is None:
            if http is None:
                http = make_urllib_transport(api.get("ca_bundle"))
            client = GitHubBillingClient(api["base_url"], str(api["api_version"]), enterprise, get_token(token),
                                         transport=http, sleep=sleep, clock=clock)
        return client

    pulls = fetch_exports(get_client, list(api["report_types"]), start, end, folder, refresh,
                          float(api["poll_timeout_s"]), int(api["max_days_per_export"]), clock)

    def joined(ps: list[ExportPull]) -> pd.DataFrame:
        frames = [p.frame for p in ps if len(p.frame.columns)]
        return pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()

    norm = {rt: normalize_export(joined(ps), rt, api.get("aliases") or {}) for rt, ps in pulls.items()}
    combined, by_source = combine(norm)

    all_pulls = [p for ps in pulls.values() for p in ps]
    origins = pd.Series([p.origin for p in all_pulls]).value_counts()
    source_rows = [("Data source", "api"), ("API host", urllib.parse.urlsplit(api["base_url"]).netloc),
                   ("Enterprise", enterprise), ("Window", f"{start} to {end}"),
                   ("Report types", ", ".join(pulls)),
                   ("Exports", f"{len(all_pulls)} ({', '.join(f'{n} {o}' for o, n in origins.items())})")]
    quality: dict[str, pd.DataFrame] = {
        "dq_source": pd.DataFrame(source_rows, columns=["item", "value"]),
        "dq_source_exports": pd.DataFrame(
            [(p.report_type, p.start, p.end, p.export_id, p.created_at, p.origin, p.files, len(p.frame))
             for p in all_pulls],
            columns=["report_type", "start_date", "end_date", "export_id", "created_at", "loaded_from", "files",
                     "rows"]),
        "dq_rows_by_source": by_source,
        "dq_source_unmapped_columns": pd.DataFrame(
            [(rt, c, n) for rt, ne in norm.items() for c, n in sorted(ne.unmapped.items())],
            columns=["report_type", "source_column", "non_blank_values"]),
        "dq_source_columns_added_blank": pd.DataFrame(
            [(rt, c) for rt, ne in norm.items() for c in ne.filled_blank], columns=["report_type", "input_column"]),
        "dq_source_date_parse_failures": pd.DataFrame(
            [(rt, ne.date_failures, "; ".join(ne.date_samples)) for rt, ne in norm.items()],
            columns=["report_type", "rows", "sample_values"]),
    }
    if "detailed" in norm and "ai_credit" in norm:
        quality["dq_ai_reconciliation"] = reconcile_ai(norm["detailed"].frame, norm["ai_credit"].frame,
                                                       float(api["reconcile_tolerance_usd"]))
    label = f"GitHub API enterprise usage exports ({', '.join(pulls)}): {enterprise}, {start} to {end}"
    log.info("Combined %d rows from the API exports", len(combined))
    return ApiPull(combined, quality, label)


def csv_source_quality(source: CsvSource, rows: int) -> dict[str, pd.DataFrame]:
    """Data_Quality source tables for a plain CSV run."""
    return {
        "dq_source": pd.DataFrame([("Data source", "csv"), ("Input file", source.path.name)], columns=["item", "value"]),
        "dq_rows_by_source": pd.DataFrame([{"report_type": "csv", "rows_in_export": rows, "rows_used": rows,
                                            "rows_not_used": 0, "note": ""}]),
    }


# ============================================================================
# finops/assumptions.py
# Single list of report assumptions used by the Assumptions sheet and the PDF.
#
# The same list is written out in the copilot_finops.py module docstring and in
# README.md. tests/test_report.py checks that the three copies stay in step.
# ============================================================================

from typing import Any

import pandas as pd

P85_INTERPRETATION = (
    "Standard usage is each user's daily spend capped at their own 85th percentile. "
    "Spend above that cap is treated as spike usage. The baseline forecast is built only "
    "from standard usage. Spike usage is shown as an upper band, not added to the baseline."
)

FORECAST_METHOD = (
    "Build a daily per-user series of net cost. Compute each user's percentile cap of daily "
    "cost over active days in the lookback window (users with fewer than min_active_days "
    "active days are not capped). Baseline is each user-day capped at the user's cap; spike "
    "is everything above. Sum the baseline by month over complete months only. With at least "
    "min_months_for_trend complete months fit a linear trend, otherwise use a flat average "
    "run rate. Forecast the horizon_months calendar months after the last complete month. "
    "upper_band = baseline_forecast * (1 + mean monthly spike ratio, spike / baseline). "
    "lower_band = baseline_forecast * (1 - MAPE), where MAPE comes from refitting on all but "
    "the last complete month and predicting it, capped at mape_cap. Negative trends are "
    "floored at 0."
)

# (topic, assumption, config key or "")
ASSUMPTIONS: list[tuple[str, str, str]] = [
    ("Data start",
     "Data starts 2026-06-01. Rows dated earlier are excluded by the date guard and counted in Data_Quality.",
     "data_start_date"),
    ("Billing model",
     "All usage is native AI credit billing. quantity is AI credits; gross_amount and net_amount are dollars. "
     "aic_quantity and aic_gross_amount are ignored; a warning is logged if any are non-zero.",
     ""),
    ("Scope",
     "Usage cost only. No seat or license cost is included.",
     ""),
    ("No adoption or delivery metrics",
     "No adoption or delivery output metrics. Those require the seats API and PR or commit data. "
     "Active billable users is a usage count (distinct users with usage rows in the month), not adoption.",
     ""),
    ("Actual cost",
     "net_amount is actual cost for showback. gross_amount is kept for list-price views.",
     ""),
    ("Rate efficiency",
     "rate_efficiency = net_amount / gross_amount, the share of list price actually paid. Null when "
     "gross_amount is 0. Group values are weighted: sum(net_amount) / sum(gross_amount).",
     "metrics.rate_efficiency"),
    ("Overage exposure",
     "overage_exposure = net cost of usage beyond the included monthly allotment (total_monthly_quota, in AI "
     "credits), per user per month. The quota is the max value per user-month. Credits past the quota are "
     "found in date order and the crossing row is prorated. Rows with no quota value carry no overage exposure.",
     "metrics.overage_exposure"),
    ("Standard usage (P85)",
     P85_INTERPRETATION,
     "forecast.percentile"),
    ("P85 active days",
     "Each user's percentile is computed over days with usage rows, not over zero-filled calendar days. "
     "Users with fewer than min_active_days active days in the lookback are not capped.",
     "forecast.min_active_days"),
    ("Lookback",
     "Caps and the trend fit use the most recent lookback_months complete months. Default is all complete months.",
     "forecast.lookback_months"),
    ("Forecast method",
     FORECAST_METHOD,
     "forecast.min_months_for_trend, forecast.horizon_months, forecast.spike_ratio_basis, forecast.mape_cap"),
    ("Insufficient history",
     "With only one complete month the MAPE is undefined and the lower band equals the baseline forecast. "
     "With no complete month no forecast is produced.",
     ""),
    ("Director forecast",
     "Each Director baseline is forecast with the same method and months as the org, so the baselines add up "
     "to the org total. Org bands are allocated to Directors in proportion to baseline so bands reconcile "
     "exactly. Independent Director bands are shown for reference. Rounding differences are reported.",
     ""),
    ("Partial month",
     "A month is complete when its last day is on or before the as-of date (default today). Partial months are "
     "shown in showback with complete_month = False, excluded from caps and fitting, and shown as actual to "
     "date next to their forecast. Rows dated after the as-of date are excluded.",
     "--as-of"),
    ("Organizational mapping",
     "Department, Cost_Center_Clean and Director come from mapping.csv when given: a username rule wins over a "
     "cost_center_name rule. Without a match the input columns are used. Anything still blank is labeled "
     "Unallocated and reported on the PDF summary page and the Data_Quality sheet. Unallocated spend on the "
     "summary page is net cost "
     "where Director is Unallocated.",
     "--mapping, labels.unallocated"),
    ("Recomputed columns",
     "Month, Rate Efficiency and Overage Exposure in the input are ignored and recomputed.",
     ""),
    ("Duplicates",
     "Duplicate rows (date + user_id + model + sku + repository) are reported, not dropped.",
     ""),
    ("Cost per 1M tokens",
     "Net cost divided by the sum of input, output, cache_read, cache_write, image_input and image_output "
     "tokens, times 1,000,000. An input plus output only version is also shown.",
     "tokenomics.cost_per_million_token_columns"),
    ("Spend concentration",
     "Top users are the ceiling of top_user_share times active billable users (minimum 1). Top repositories "
     "are the top_repos repositories by net cost.",
     "concentration.top_user_share, concentration.top_repos"),
    ("Spend drivers",
     "Net spend = active users x tokens per user x AI credits per token x net cost per credit. Each month's change from the prior complete month is split by changing one factor at a time in that order: active users, usage volume per user, model mix and rate per credit. The four parts add up exactly to the change. With no users in one of the months the whole change is active users; with tokens missing, model mix is folded into usage volume; with prior credits missing, rate is folded into model mix.",
     ""),
    ("Cost per user distribution",
     "Percentiles (P50, P75, P90, P99), mean and max of each active user's monthly net cost, by month and by Director. The PDF and the summary use complete months only.",
     ""),
    ("Quota utilization",
     'Utilization = AI credits used / total_monthly_quota per user-month, with the quota collapsed as for overage exposure. Bands: under 25%, 25% to 50%, 50% to 100%, over 100%; users with no quota are counted separately. A user-month counts under the Director with the most net spend that month. Unused included credits are valued at the average net cost per credit as an indicator of unused capacity, not a refund.',
     "metrics.overage_exposure.quota_column"),
    ("Model substitution savings",
     'Savings = tokens x (model net cost per 1M tokens - target model net cost per 1M tokens) / 1,000,000 x share moved, for each shift share. Target cost per 1M tokens is taken over all complete months. Targets come from unit_economics.substitutions; when none are configured every model is compared with the cheapest model in the data with non-zero net cost, an illustrative upper bound. The summary uses the latest complete month and annualizes it by 12.',
     "unit_economics.substitutions, unit_economics.shift_shares"),
]


def assumptions_table(cfg: dict[str, Any]) -> pd.DataFrame:
    """Assumptions with the configured value of each key, for the Assumptions sheet."""
    def lookup(key: str) -> str:
        values = []
        for k in [p.strip() for p in key.split(",") if p.strip()]:
            if k.startswith("--"):
                continue
            node: Any = cfg
            for part in k.split("."):
                node = node.get(part) if isinstance(node, dict) else None
            if isinstance(node, dict):
                node = {kk: vv for kk, vv in node.items() if kk != "description"}
            values.append(f"{k}={node}")
        return "; ".join(values)

    return pd.DataFrame(
        [{"topic": t, "assumption": a, "config_key": k, "configured_value": lookup(k)} for t, a, k in ASSUMPTIONS]
    )


# ============================================================================
# finops/showback.py
# Monthly showback tables by organizational, user, model and workload groupings.
# ============================================================================

from typing import Any

import pandas as pd


USERS_COL = "active_billable_users_usage_count"


def prev_month(month: str) -> str:
    """Return the YYYY-MM string for the month before month."""
    return (pd.Period(month, "M") - 1).strftime("%Y-%m")


def summarize(df: pd.DataFrame, keys: list[str], complete_months: list[str]) -> pd.DataFrame:
    """Aggregate usage by month and keys with the standard showback measures.

    Columns: month, keys, complete_month, active billable users (usage count),
    credits, gross_cost, net_cost, cost_per_active_billable_user,
    rate_efficiency (weighted), overage_exposure, mom_change_usd, mom_change_pct.

    Month-over-month change compares net_cost with the same group in the prior
    month. When the prior month is before the data window it is null. When the
    group had no spend in the prior month the dollar change equals net_cost and
    the percent change is null.
    """
    g = (
        df.groupby(["month", *keys], as_index=False, dropna=False)
        .agg(
            **{
                USERS_COL: ("username", "nunique"),
                "credits": ("quantity", "sum"),
                "gross_cost": ("gross_amount", "sum"),
                "net_cost": ("net_amount", "sum"),
                "overage_exposure": ("overage_exposure", "sum"),
            }
        )
    )
    g["cost_per_active_billable_user"] = safe_div(g["net_cost"], g[USERS_COL])
    g["rate_efficiency"] = safe_div(g["net_cost"], g["gross_cost"])
    months_in_data = set(df["month"].unique())
    g["_prev"] = g["month"].map(prev_month)
    prior = g[["month", *keys, "net_cost"]].rename(columns={"month": "_prev", "net_cost": "_prev_net"})
    g = g.merge(prior, on=["_prev", *keys], how="left")
    has_prior_month = g["_prev"].isin(months_in_data)
    g["_prev_net"] = g["_prev_net"].where(~has_prior_month, g["_prev_net"].fillna(0.0))
    g["mom_change_usd"] = g["net_cost"] - g["_prev_net"]
    g["mom_change_pct"] = safe_div(g["mom_change_usd"], g["_prev_net"])
    g["complete_month"] = g["month"].isin(complete_months)
    cols = [
        "month",
        *keys,
        "complete_month",
        USERS_COL,
        "credits",
        "gross_cost",
        "net_cost",
        "cost_per_active_billable_user",
        "rate_efficiency",
        "overage_exposure",
        "mom_change_usd",
        "mom_change_pct",
    ]
    return g[cols].sort_values(["month", "net_cost"], ascending=[True, False]).reset_index(drop=True)


def org_monthly(df: pd.DataFrame, complete_months: list[str]) -> pd.DataFrame:
    """Organization total by month."""
    return summarize(df, [], complete_months)


def top_users(df: pd.DataFrame, complete_months: list[str], top_n: int) -> pd.DataFrame:
    """Monthly rows for the top N users by net cost over the whole window.

    Adds rank and the user's most frequent director and department.
    """
    totals = df.groupby("username")["net_amount"].sum().sort_values(ascending=False)
    keep = totals.head(int(top_n)).index
    sub = df[df["username"].isin(keep)]
    out = summarize(sub, ["username"], complete_months)
    org = (
        sub.groupby("username")[["director", "department"]]
        .agg(lambda s: s.value_counts().index[0])
        .reset_index()
    )
    rank = pd.DataFrame({"username": keep, "rank_by_window_net_cost": range(1, len(keep) + 1)})
    out = out.merge(org, on="username", how="left").merge(rank, on="username", how="left")
    lead = ["month", "rank_by_window_net_cost", "username", "director", "department"]
    rest = [c for c in out.columns if c not in lead]
    return out[lead + rest].sort_values(["month", "rank_by_window_net_cost"]).reset_index(drop=True)


def build_showback(df: pd.DataFrame, complete_months: list[str], cfg: dict[str, Any]) -> dict[str, pd.DataFrame]:
    """Build every showback table keyed by a stable table name."""
    return {
        "org_monthly": org_monthly(df, complete_months),
        "showback_director": summarize(df, ["director"], complete_months),
        "showback_department": summarize(df, ["director", "department"], complete_months),
        "showback_cost_center": summarize(df, ["cost_center_clean"], complete_months),
        "users_top_n": top_users(df, complete_months, cfg["showback"]["top_n_users"]),
        "by_model": summarize(df, ["model"], complete_months),
        "by_sku": summarize(df, ["sku"], complete_months),
        "by_product": summarize(df, ["product"], complete_months),
        "by_repository": summarize(df, ["repository"], complete_months),
        "by_app_client": summarize(df, ["app_client_id", "workload"], complete_months),
    }


# ============================================================================
# finops/tokenomics.py
# Token economics by model and month, plus spend concentration.
# ============================================================================

import math
from typing import Any

import pandas as pd



def model_tokenomics(df: pd.DataFrame, cfg: dict[str, Any]) -> pd.DataFrame:
    """Per model and month: token volumes, cost per 1M tokens and ratios.

    cost_per_1m_tokens uses net cost over the token columns named in
    config tokenomics.cost_per_million_token_columns (default all types).
    cost_per_1m_io_tokens uses input + output only.
    cache_hit_ratio = cache_read / (input + cache_read).
    output_to_input_ratio = output / input.
    """
    cols = list(cfg["tokenomics"]["cost_per_million_token_columns"])
    g = df.groupby(["month", "model"], as_index=False).agg(
        **{c: (c, "sum") for c in TOKEN_COLUMNS},
        credits=("quantity", "sum"),
        gross_cost=("gross_amount", "sum"),
        net_cost=("net_amount", "sum"),
    )
    g["image_tokens"] = g["image_input"] + g["image_output"]
    g["total_tokens"] = g[cols].sum(axis=1)
    g["cost_per_1m_tokens"] = safe_div(g["net_cost"] * 1e6, g["total_tokens"])
    g["cost_per_1m_io_tokens"] = safe_div(g["net_cost"] * 1e6, g["input"] + g["output"])
    g["cache_hit_ratio"] = safe_div(g["cache_read"], g["input"] + g["cache_read"])
    g["output_to_input_ratio"] = safe_div(g["output"], g["input"])
    order = [
        "month", "model", "input", "output", "cache_read", "cache_write", "image_input",
        "image_output", "image_tokens", "total_tokens", "credits", "gross_cost", "net_cost",
        "cost_per_1m_tokens", "cost_per_1m_io_tokens", "cache_hit_ratio", "output_to_input_ratio",
    ]
    return g[order].sort_values(["month", "net_cost"], ascending=[True, False]).reset_index(drop=True)


def model_tokenomics_window(df: pd.DataFrame, cfg: dict[str, Any]) -> pd.DataFrame:
    """Same measures as model_tokenomics over the whole data window (used for the chart)."""
    tmp = df.assign(month="All")
    return model_tokenomics(tmp, cfg)


def _concentration_row(sub: pd.DataFrame, period: str, cfg: dict[str, Any]) -> dict[str, Any]:
    ccfg = cfg["concentration"]
    total = float(sub["net_amount"].sum())
    users = sub.groupby("username")["net_amount"].sum().sort_values(ascending=False)
    n_top = max(1, math.ceil(len(users) * float(ccfg["top_user_share"]))) if len(users) else 0
    repos = sub.groupby("repository")["net_amount"].sum().sort_values(ascending=False)
    n_repo = int(ccfg["top_repos"])
    return {
        "period": period,
        "net_cost": total,
        "active_billable_users_usage_count": len(users),
        "top_user_count": n_top,
        "top_users_net_cost": float(users.head(n_top).sum()),
        "top_users_share": safe_div(float(users.head(n_top).sum()), total),
        "repository_count": len(repos),
        "top_repos_net_cost": float(repos.head(n_repo).sum()),
        "top_repos_share": safe_div(float(repos.head(n_repo).sum()), total),
        "top_repos": "; ".join(str(r) for r in repos.head(n_repo).index),
    }


def concentration(df: pd.DataFrame, cfg: dict[str, Any]) -> pd.DataFrame:
    """Share of net cost from the top share of users and the top N repositories.

    One row for the whole window ("All") and one per month. The top user count
    is the ceiling of top_user_share times active users, minimum 1.
    """
    rows = [_concentration_row(df, "All", cfg)]
    for month, sub in df.groupby("month"):
        rows.append(_concentration_row(sub, str(month), cfg))
    return pd.DataFrame(rows)


def top_repositories(df: pd.DataFrame, cfg: dict[str, Any]) -> pd.DataFrame:
    """Top repositories by net cost over the whole window with their share."""
    total = df["net_amount"].sum()
    repos = (
        df.groupby("repository", as_index=False)
        .agg(net_cost=("net_amount", "sum"), active_billable_users_usage_count=("username", "nunique"))
        .sort_values("net_cost", ascending=False)
        .head(int(cfg["concentration"]["top_repos"]))
    )
    repos["share_of_net_cost"] = safe_div(repos["net_cost"], total)
    return repos.reset_index(drop=True)


def build_tokenomics(df: pd.DataFrame, cfg: dict[str, Any]) -> dict[str, pd.DataFrame]:
    """Build every tokenomics table keyed by a stable table name."""
    return {
        "tokenomics_model_month": model_tokenomics(df, cfg),
        "tokenomics_model_window": model_tokenomics_window(df, cfg),
        "concentration": concentration(df, cfg),
        "top_repositories": top_repositories(df, cfg),
    }


# ============================================================================
# finops/unit_economics.py
# Unit economics: spend drivers, cost per user distribution, quota use and model substitution savings.
#
# Spend drivers split each month's change in net spend into four parts with a
# sequential substitution that adds up exactly to the change:
#
#     spend = users x tokens per user x credits per token x cost per credit
#
#     users effect         = spend at the new user count, old everything else, minus old spend
#     usage volume effect  = then also the new tokens per user
#     model mix effect     = then also the new credits per token (pricier models use more credits per token)
#     rate effect          = then also the new cost per credit (discounts and price changes)
#
# When a group has no users in the prior month the whole change is the users
# effect. When tokens are missing in either month the model mix effect is folded
# into usage volume. When credits are missing in the prior month the rate effect
# is folded into model mix.
# ============================================================================

from typing import Any

import numpy as np
import pandas as pd


USERS_COL = "active_billable_users_usage_count"
DRIVER_METHOD = (
    "Net spend = active users x tokens per user x AI credits per token x net cost per credit. The change from one "
    "complete month to the next is split by changing one factor at a time in that order: active users (more or "
    "fewer people), usage volume per user (tokens), model mix (pricier models use more credits per token) and "
    "rate per credit (discounts and price changes). The four parts add up exactly to the change. When a group has "
    "no users in one of the months the whole change is counted as active users. When tokens are missing, model "
    "mix is folded into usage volume; when prior credits are missing, rate is folded into model mix."
)
DRIVER_COLS = ["change_from_users_usd", "change_from_usage_volume_usd", "change_from_model_mix_usd", "change_from_rate_usd"]
DRIVER_LABELS = {
    "change_from_users_usd": "Active users",
    "change_from_usage_volume_usd": "Usage volume per user",
    "change_from_model_mix_usd": "Model mix",
    "change_from_rate_usd": "Rate per credit",
}
QUOTA_BANDS = [
    ("users_under_25pct_of_quota", "Under 25%", 0.0, 0.25),
    ("users_25_to_50pct_of_quota", "25% to 50%", 0.25, 0.50),
    ("users_50_to_100pct_of_quota", "50% to 100%", 0.50, 1.0),
    ("users_over_100pct_of_quota", "Over 100%", 1.0, np.inf),
]
NO_QUOTA_COL = "users_with_no_quota"
PERCENTILES = [("p50", 0.50), ("p75", 0.75), ("p90", 0.90), ("p99", 0.99)]


def _token_total(df: pd.DataFrame, cfg: dict[str, Any]) -> pd.Series:
    return df[list(cfg["tokenomics"]["cost_per_million_token_columns"])].sum(axis=1)


# ---------------------------------------------------------------- spend drivers

def decompose_change(s0: float, u0: float, t0: float, c0: float,
                     s1: float, u1: float, t1: float, c1: float) -> tuple[float, float, float, float]:
    """Split s1 - s0 into (users, usage volume, model mix, rate) effects that add up exactly.

    s is net spend, u active users, t tokens and c AI credits for the prior (0)
    and current (1) month. See the module docstring for the fallbacks.
    """
    if u0 <= 0 or u1 <= 0:
        return (s1 - s0, 0.0, 0.0, 0.0)
    s_users = s0 * u1 / u0
    s_mix = c1 * s0 / c0 if c0 > 0 else s1
    s_volume = t1 * s0 / t0 if t0 > 0 and t1 > 0 else s_mix
    return (s_users - s0, s_volume - s_users, s_mix - s_volume, s1 - s_mix)


def _monthly_totals(df: pd.DataFrame, keys: list[str], cfg: dict[str, Any]) -> pd.DataFrame:
    return (
        df.assign(_tokens=_token_total(df, cfg))
        .groupby(["month", *keys], as_index=False, dropna=False)
        .agg(net_cost=("net_amount", "sum"), users=("username", "nunique"), tokens=("_tokens", "sum"),
             credits=("quantity", "sum"))
    )


def spend_drivers(df: pd.DataFrame, keys: list[str], complete_months: list[str], cfg: dict[str, Any]) -> pd.DataFrame:
    """Month-over-month change in net spend split into drivers, for each pair of consecutive complete months."""
    months = sorted(complete_months)
    pairs = [(a, b) for a, b in zip(months, months[1:]) if (pd.Period(b, "M") - 1).strftime("%Y-%m") == a]
    cols = ["month", "prior_month", *keys, "prior_net_cost", "net_cost", "change_usd", *DRIVER_COLS,
            f"prior_{USERS_COL}", USERS_COL, "prior_tokens_per_user", "tokens_per_user",
            "prior_credits_per_1k_tokens", "credits_per_1k_tokens", "prior_cost_per_credit", "cost_per_credit"]
    if not pairs:
        return pd.DataFrame(columns=cols)
    tot = _monthly_totals(df[df["month"].isin(months)], keys, cfg)
    groups = tot[keys].drop_duplicates() if keys else pd.DataFrame(index=[0])
    rows = []
    for prior, cur in pairs:
        for _, g in groups.iterrows():
            sel0, sel1 = tot["month"] == prior, tot["month"] == cur
            for k in keys:
                sel0 &= tot[k] == g[k]
                sel1 &= tot[k] == g[k]
            r0 = tot[sel0].iloc[0] if sel0.any() else None
            r1 = tot[sel1].iloc[0] if sel1.any() else None
            v0 = [float(r0[c]) if r0 is not None else 0.0 for c in ("net_cost", "users", "tokens", "credits")]
            v1 = [float(r1[c]) if r1 is not None else 0.0 for c in ("net_cost", "users", "tokens", "credits")]
            effects = decompose_change(*v0, *v1)
            row = {"month": cur, "prior_month": prior, **{k: g[k] for k in keys},
                   "prior_net_cost": v0[0], "net_cost": v1[0], "change_usd": v1[0] - v0[0],
                   **dict(zip(DRIVER_COLS, effects)),
                   f"prior_{USERS_COL}": int(v0[1]), USERS_COL: int(v1[1])}
            for tag, (s, u, t, c) in (("prior_", v0), ("", v1)):
                row[f"{tag}tokens_per_user"] = safe_div(t, u)
                row[f"{tag}credits_per_1k_tokens"] = safe_div(c * 1000, t)
                row[f"{tag}cost_per_credit"] = safe_div(s, c)
            rows.append(row)
    out = pd.DataFrame(rows, columns=cols)
    return out.sort_values(["month", "change_usd"], ascending=[True, False]).reset_index(drop=True)


def driver_sentence(row: pd.Series | None) -> str:
    """Plain-language summary of one org spend driver row."""
    if row is None:
        return "Spend drivers need at least two consecutive complete months."
    change = row["change_usd"]
    direction = "rose" if change > 0 else "fell" if change < 0 else "was flat"
    parts = []
    for col in DRIVER_COLS:
        v = row[col]
        if abs(v) >= 0.005:
            parts.append(f"{'+' if v >= 0 else '-'}${abs(v):,.2f} from {DRIVER_LABELS[col].lower()}")
    detail = "; ".join(parts) if parts else "no measurable drivers"
    return (f"Net spend {direction} by ${abs(change):,.2f} from {row['prior_month']} to {row['month']}: {detail} "
            f"({row[f'prior_{USERS_COL}']:,} to {row[USERS_COL]:,} active users).")


# ---------------------------------------------------------------- cost per user distribution

def user_cost_distribution(df: pd.DataFrame, keys: list[str], complete_months: list[str]) -> pd.DataFrame:
    """Spread of monthly net cost per active user: mean, percentiles and max, by month and keys.

    A user who appears under two groups in a month counts in each with the cost
    incurred there.
    """
    per_user = df.groupby(["month", *keys, "username"], as_index=False, dropna=False)["net_amount"].sum()
    rows = []
    for gk, sub in per_user.groupby(["month", *keys], dropna=False):
        gk = gk if isinstance(gk, tuple) else (gk,)
        v = sub["net_amount"].to_numpy(dtype=float)
        row = dict(zip(["month", *keys], gk))
        row.update({USERS_COL: len(v), "net_cost": v.sum(), "cost_per_user_mean": v.mean()})
        for name, q in PERCENTILES:
            row[f"cost_per_user_{name}"] = float(np.quantile(v, q))
        row["cost_per_user_max"] = v.max()
        row["p90_to_median_ratio"] = safe_div(row["cost_per_user_p90"], row["cost_per_user_p50"])
        rows.append(row)
    out = pd.DataFrame(rows)
    if out.empty:
        return out
    out.insert(1 + len(keys), "complete_month", out["month"].isin(complete_months))
    return out.sort_values(["month", "net_cost"], ascending=[True, False]).reset_index(drop=True)


# ---------------------------------------------------------------- quota utilization

def _user_months(df: pd.DataFrame, cfg: dict[str, Any]) -> pd.DataFrame:
    """One row per user and month with credits, quota and the Director with the most spend."""
    qcol = cfg["metrics"]["overage_exposure"]["quota_column"]
    agg = cfg["metrics"]["overage_exposure"]["quota_aggregation"]
    um = df.groupby(["month", "username"], as_index=False).agg(
        credits=("quantity", "sum"), quota=(qcol, agg), net_cost=("net_amount", "sum"))
    top_dir = (df.groupby(["month", "username", "director"], as_index=False)["net_amount"].sum()
               .sort_values("net_amount", ascending=False).drop_duplicates(["month", "username"]))
    um = um.merge(top_dir[["month", "username", "director"]], on=["month", "username"], how="left")
    has_quota = um["quota"].notna() & (um["quota"] > 0)
    um["utilization"] = safe_div(um["credits"], um["quota"].where(has_quota))
    um["used_within_quota"] = np.minimum(um["credits"], um["quota"]).where(has_quota, 0.0)
    um["unused_quota"] = (um["quota"] - um["credits"]).clip(lower=0).where(has_quota, 0.0)
    um["over_quota"] = (um["credits"] - um["quota"]).clip(lower=0).where(has_quota, 0.0)
    um["has_quota"] = has_quota
    return um


def quota_utilization(df: pd.DataFrame, keys: list[str], complete_months: list[str], cfg: dict[str, Any]) -> pd.DataFrame:
    """Users by share of included monthly credits used, plus unused and overage credits.

    Each user-month is assigned to the Director with the most net spend that
    month when keys is ["director"]. Unused included credits are valued at the
    month's average net cost per credit for the same group.
    """
    um = _user_months(df, cfg)
    rows = []
    for gk, sub in um.groupby(["month", *keys], dropna=False):
        gk = gk if isinstance(gk, tuple) else (gk,)
        q = sub[sub["has_quota"]]
        row = dict(zip(["month", *keys], gk))
        row[USERS_COL] = len(sub)
        for col, _label, lo, hi in QUOTA_BANDS:
            row[col] = int(((q["utilization"] >= lo) & (q["utilization"] < hi)).sum())
        row[NO_QUOTA_COL] = int((~sub["has_quota"]).sum())
        row["included_credits"] = float(q["quota"].sum())
        row["credits_used_within_quota"] = float(q["used_within_quota"].sum())
        row["quota_used_share"] = safe_div(row["credits_used_within_quota"], row["included_credits"])
        row["median_user_quota_used_share"] = float(q["utilization"].median()) if len(q) else np.nan
        row["unused_included_credits"] = float(q["unused_quota"].sum())
        row["overage_credits"] = float(q["over_quota"].sum())
        row["cost_per_credit"] = safe_div(float(sub["net_cost"].sum()), float(sub["credits"].sum()))
        row["unused_included_value_usd"] = row["unused_included_credits"] * row["cost_per_credit"] \
            if pd.notna(row["cost_per_credit"]) else np.nan
        rows.append(row)
    out = pd.DataFrame(rows)
    if out.empty:
        return out
    out.insert(1 + len(keys), "complete_month", out["month"].isin(complete_months))
    sort = ["month", "unused_included_value_usd"] if keys else ["month"]
    return out.sort_values(sort, ascending=[True, False][: len(sort)]).reset_index(drop=True)


# ---------------------------------------------------------------- model substitution savings

def _model_rates(df: pd.DataFrame, cfg: dict[str, Any]) -> pd.DataFrame:
    g = (df.assign(_tokens=_token_total(df, cfg)).groupby("model", as_index=False)
         .agg(tokens=("_tokens", "sum"), net_cost=("net_amount", "sum")))
    g["cost_per_1m_tokens"] = safe_div(g["net_cost"] * 1e6, g["tokens"])
    return g


def substitution_targets(df: pd.DataFrame, complete_months: list[str], cfg: dict[str, Any]) -> tuple[dict[str, str], str]:
    """Return (model -> cheaper model, mode). Configured pairs win; otherwise every model maps to the cheapest one."""
    configured = dict(cfg.get("unit_economics", {}).get("substitutions") or {})
    if configured:
        return {str(k): str(v) for k, v in configured.items()}, "configured"
    rates = _model_rates(df[df["month"].isin(complete_months)], cfg)
    rates = rates[(rates["tokens"] > 0) & (rates["net_cost"] > 0)]
    if rates.empty:
        return {}, "cheapest"
    cheapest = str(rates.sort_values("cost_per_1m_tokens").iloc[0]["model"])
    return {str(m): cheapest for m in rates["model"] if m != cheapest}, "cheapest"


def model_substitution(df: pd.DataFrame, complete_months: list[str], cfg: dict[str, Any]) -> tuple[pd.DataFrame, str]:
    """Estimated monthly savings if a share of each model's tokens ran on its cheaper target model.

    The target model's cost per 1M tokens is taken over all complete months.
    savings = tokens x (model cost per 1M - target cost per 1M) / 1,000,000 x share.
    Rows are only kept when the target is cheaper. Returns (table, mode).
    """
    shares = [float(s) for s in cfg.get("unit_economics", {}).get("shift_shares", [0.10, 0.25, 0.50])]
    share_cols = [f"savings_at_{round(s * 100):d}pct_shift_usd" for s in shares]
    cols = ["month", "model", "target_model", "total_tokens", "net_cost", "cost_per_1m_tokens",
            "target_cost_per_1m_tokens", "savings_full_shift_usd", *share_cols]
    targets, mode = substitution_targets(df, complete_months, cfg)
    comp = df[df["month"].isin(complete_months)]
    target_rate = _model_rates(comp, cfg).set_index("model")["cost_per_1m_tokens"]
    rows = []
    for month, sub in comp.groupby("month"):
        rates = _model_rates(sub, cfg)
        for _, r in rates.iterrows():
            tgt = targets.get(str(r["model"]))
            if not tgt or tgt not in target_rate.index or pd.isna(r["cost_per_1m_tokens"]):
                continue
            gap = r["cost_per_1m_tokens"] - target_rate[tgt]
            if gap <= 0:
                continue
            full = r["tokens"] * gap / 1e6
            rows.append({"month": month, "model": r["model"], "target_model": tgt, "total_tokens": r["tokens"],
                         "net_cost": r["net_cost"], "cost_per_1m_tokens": r["cost_per_1m_tokens"],
                         "target_cost_per_1m_tokens": target_rate[tgt], "savings_full_shift_usd": full,
                         **{c: full * s for c, s in zip(share_cols, shares)}})
    out = pd.DataFrame(rows, columns=cols)
    return out.sort_values(["month", "savings_full_shift_usd"], ascending=[True, False]).reset_index(drop=True), mode


def substitution_summary(sub: pd.DataFrame) -> pd.DataFrame:
    """Latest complete month savings by shift share, with the annualized (x12) figure."""
    share_cols = [c for c in sub.columns if c.startswith("savings_at_")]
    if sub.empty:
        return pd.DataFrame(columns=["shift_share", "month", "monthly_savings_usd", "annualized_savings_usd"])
    latest = sub["month"].max()
    last = sub[sub["month"] == latest]
    rows = []
    for c in [*share_cols, "savings_full_shift_usd"]:
        label = "100%" if c == "savings_full_shift_usd" else c.split("_")[2].replace("pct", "%")
        total = float(last[c].sum())
        rows.append({"shift_share": label, "month": latest, "monthly_savings_usd": total,
                     "annualized_savings_usd": total * 12})
    return pd.DataFrame(rows)


# ---------------------------------------------------------------- entry point

def build_unit_economics(df: pd.DataFrame, complete_months: list[str], cfg: dict[str, Any]) -> dict[str, Any]:
    """Every unit economics table keyed by a stable name, plus the substitution mode."""
    sub, mode = model_substitution(df, complete_months, cfg)
    return {
        "drivers_org": spend_drivers(df, [], complete_months, cfg),
        "drivers_director": spend_drivers(df, ["director"], complete_months, cfg),
        "user_cost_org": user_cost_distribution(df, [], complete_months),
        "user_cost_director": user_cost_distribution(df, ["director"], complete_months),
        "quota_org": quota_utilization(df, [], complete_months, cfg),
        "quota_director": quota_utilization(df, ["director"], complete_months, cfg),
        "substitution": sub,
        "substitution_summary": substitution_summary(sub),
        "substitution_mode": mode,
    }


# ============================================================================
# finops/forecast.py
# Standard-usage (P85) baseline forecast with spike and error bands.
#
# Standard usage is each user's daily spend capped at their own 85th percentile.
# Spend above that cap is treated as spike usage. The baseline forecast is built
# only from standard usage. Spike usage is shown as an upper band, not added to
# the baseline.
# ============================================================================

import logging
from dataclasses import dataclass, field
from datetime import date
from typing import Any

import numpy as np
import pandas as pd

log = logging.getLogger(__name__)

METHOD_LINEAR = "linear_trend"
METHOD_FLAT = "flat_run_rate"


@dataclass
class SeriesForecast:
    """Forecast of one monthly baseline series."""

    baseline: np.ndarray
    method: str
    mape: float | None
    holdout_method: str | None
    holdout_actual: float | None
    holdout_predicted: float | None
    floored: bool


@dataclass
class ForecastResult:
    """Everything the report needs from the forecast step."""

    history: pd.DataFrame
    org: pd.DataFrame
    director: pd.DataFrame
    reconciliation: pd.DataFrame
    user_caps: pd.DataFrame
    params: dict[str, Any]
    notes: list[str] = field(default_factory=list)


def month_is_complete(month: str, as_of: date) -> bool:
    """A month is complete when its last calendar day is on or before as_of."""
    last_day = pd.Period(month, "M").end_time.normalize()
    return last_day <= pd.Timestamp(as_of)


def complete_months(months: list[str], as_of: date) -> list[str]:
    """Sorted months from the list that are complete as of as_of."""
    return [m for m in sorted(set(months)) if month_is_complete(m, as_of)]


def fit_window(months: list[str], as_of: date, lookback: int | None) -> list[str]:
    """Complete months used for caps and fitting, limited to the lookback."""
    comp = complete_months(months, as_of)
    return comp[-int(lookback):] if lookback else comp


def build_daily(df: pd.DataFrame, extra_keys: list[str] | None = None) -> pd.DataFrame:
    """Daily net cost per user (and optional extra keys such as director)."""
    keys = ["username", "date", "month", *(extra_keys or [])]
    return df.groupby(keys, as_index=False)["net_amount"].sum().rename(columns={"net_amount": "cost"})


def compute_user_caps(
    daily: pd.DataFrame, fit_months: list[str], percentile: float, min_active_days: int
) -> pd.DataFrame:
    """Each user's cap: the percentile of their daily cost over active days in fit_months.

    Active days are days with usage rows. Users with fewer than min_active_days
    active days are not capped (cap is infinite).
    """
    user_day = daily.groupby(["username", "date", "month"], as_index=False)["cost"].sum()
    win = user_day[user_day["month"].isin(fit_months)]
    caps = win.groupby("username")["cost"].agg(
        active_days="count", cap=lambda s: float(np.quantile(s.to_numpy(), percentile))
    )
    caps = caps.reset_index()
    caps["capped"] = caps["active_days"] >= int(min_active_days)
    caps.loc[~caps["capped"], "cap"] = np.inf
    return caps


def apply_caps(daily: pd.DataFrame, caps: pd.DataFrame) -> pd.DataFrame:
    """Split each daily cost into baseline (standard) and spike parts.

    The cap applies to the user-day total. When a user-day spans several extra
    keys (for example two directors) the baseline is split in proportion to
    each part's cost, so baseline sums are additive across keys. Users with no
    cap (new in the partial month or too few active days) are fully baseline.
    """
    d = daily.copy()
    cap = d["username"].map(caps.set_index("username")["cap"]).fillna(np.inf)
    day_total = d.groupby(["username", "date"])["cost"].transform("sum")
    capped_total = np.minimum(day_total, cap)
    ratio = np.where(day_total != 0, capped_total / day_total.where(day_total != 0, 1.0), 1.0)
    d["baseline"] = d["cost"] * ratio
    d["spike"] = d["cost"] - d["baseline"]
    return d


def _project(y: np.ndarray, x: np.ndarray, x_future: np.ndarray, min_trend: int) -> tuple[np.ndarray, str]:
    if len(y) >= int(min_trend):
        slope, intercept = np.polyfit(x.astype(float), y.astype(float), 1)
        return intercept + slope * x_future.astype(float), METHOD_LINEAR
    return np.full(len(x_future), float(np.mean(y))), METHOD_FLAT


def forecast_series(
    y: np.ndarray, x: np.ndarray, x_future: np.ndarray, min_trend: int, mape_cap: float
) -> SeriesForecast:
    """Forecast a monthly baseline series and compute the holdout MAPE.

    Linear trend when len(y) >= min_trend, otherwise a flat average run rate.
    The MAPE holdout refits the same rule on all but the last month and
    predicts the last month. With fewer than 2 months MAPE is None.
    """
    pred, method = _project(y, x, x_future, min_trend)
    floored = bool((pred < 0).any())
    pred = np.maximum(pred, 0.0)
    mape = h_method = h_actual = h_pred = None
    if len(y) >= 2:
        hp, h_method = _project(y[:-1], x[:-1], x[-1:], min_trend)
        h_actual, h_pred = float(y[-1]), float(max(hp[0], 0.0))
        if h_actual != 0:
            mape = min(abs(h_actual - h_pred) / abs(h_actual), float(mape_cap))
    return SeriesForecast(pred, method, mape, h_method, h_actual, h_pred, floored)


def _spike_ratio(baseline: pd.Series, spike: pd.Series, basis: str) -> float:
    """Mean monthly spike ratio over the given months (months with no spend skipped)."""
    den = baseline if basis == "baseline" else baseline + spike
    mask = den > 0
    if not mask.any():
        return 0.0
    return float((spike[mask] / den[mask]).mean())


def run_forecast(df: pd.DataFrame, as_of: date, cfg: dict[str, Any]) -> ForecastResult:
    """Run the full P85 baseline forecast for the org and each Director."""
    fc = cfg["forecast"]
    pct, min_days = float(fc["percentile"]), int(fc["min_active_days"])
    min_trend, horizon = int(fc["min_months_for_trend"]), int(fc["horizon_months"])
    basis, mape_cap = fc["spike_ratio_basis"], float(fc["mape_cap"])
    notes: list[str] = []

    months = sorted(df["month"].unique())
    comp = complete_months(months, as_of)
    fit_months = fit_window(months, as_of, fc["lookback_months"])
    partial = [m for m in months if m not in comp]

    daily = build_daily(df, ["director"])
    caps = compute_user_caps(daily, fit_months, pct, min_days)
    daily = apply_caps(daily, caps)

    history = daily.groupby("month", as_index=False)[["cost", "baseline", "spike"]].sum()
    history = history.rename(columns={"cost": "actual_net_cost"})
    history["spike_ratio"] = np.where(
        (history["baseline"] if basis == "baseline" else history["actual_net_cost"]) > 0,
        history["spike"] / (history["baseline"] if basis == "baseline" else history["actual_net_cost"]),
        np.nan,
    )
    history["complete_month"] = history["month"].isin(comp)
    history["in_fit_window"] = history["month"].isin(fit_months)

    params: dict[str, Any] = {
        "as_of": str(as_of),
        "percentile": pct,
        "lookback_months": fc["lookback_months"] if fc["lookback_months"] else "all complete months",
        "min_active_days": min_days,
        "min_months_for_trend": min_trend,
        "horizon_months": horizon,
        "spike_ratio_basis": basis,
        "complete_months": ", ".join(comp) or "none",
        "partial_months_excluded_from_fit": ", ".join(partial) or "none",
        "fit_months": ", ".join(fit_months) or "none",
        "users_capped": int(caps["capped"].sum()) if len(caps) else 0,
        "users_uncapped_low_activity": int((~caps["capped"]).sum()) if len(caps) else 0,
    }

    if not fit_months:
        notes.append(
            "No complete months are available, so no forecast was produced. "
            "Rerun once at least one full calendar month of data exists."
        )
        params["method"] = "none"
        empty = pd.DataFrame()
        return ForecastResult(history, empty, empty, empty, caps, params, notes)

    hist_fit = history.set_index("month").loc[fit_months]
    x = np.array([pd.Period(m, "M").ordinal for m in fit_months])
    last = pd.Period(comp[-1], "M")
    future = [(last + i).strftime("%Y-%m") for i in range(1, horizon + 1)]
    xf = np.array([pd.Period(m, "M").ordinal for m in future])

    org_fc = forecast_series(hist_fit["baseline"].to_numpy(), x, xf, min_trend, mape_cap)
    spike_ratio = _spike_ratio(hist_fit["baseline"], hist_fit["spike"], basis)
    mape = org_fc.mape
    if mape is None:
        notes.append(
            "Only one complete month is available, so the holdout MAPE is undefined. "
            "The lower band equals the baseline forecast (insufficient history)."
        )
    if org_fc.floored:
        notes.append("The linear trend went below 0 for at least one month and was floored at 0.")
    lower_factor = 1 - (mape or 0.0)
    org = pd.DataFrame(
        {
            "month": future,
            "lower_band": org_fc.baseline * lower_factor,
            "baseline_forecast": org_fc.baseline,
            "upper_band": org_fc.baseline * (1 + spike_ratio),
        }
    )
    actual_by_month = history.set_index("month")["actual_net_cost"]
    org["actual_to_date"] = org["month"].map(actual_by_month)
    org["month_status"] = np.where(org["actual_to_date"].notna(), "partial (actual to date shown)", "future")

    params.update(
        {
            "method": org_fc.method,
            "fallback_used": org_fc.method == METHOD_FLAT,
            "spike_ratio": spike_ratio,
            "mape_holdout": mape,
            "holdout_month": fit_months[-1] if len(fit_months) >= 2 else "none",
            "holdout_method": org_fc.holdout_method or "none",
            "holdout_actual_baseline": org_fc.holdout_actual,
            "holdout_predicted_baseline": org_fc.holdout_predicted,
            "forecast_months": ", ".join(future),
        }
    )

    director, recon = _director_forecast(daily, fit_months, x, future, xf, org, cfg, notes)
    return ForecastResult(history, org, director, recon, caps, params, notes)


def _director_forecast(
    daily: pd.DataFrame,
    fit_months: list[str],
    x: np.ndarray,
    future: list[str],
    xf: np.ndarray,
    org: pd.DataFrame,
    cfg: dict[str, Any],
    notes: list[str],
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Forecast each Director and reconcile to the org total.

    Baselines are forecast bottom-up with the same method and months as the
    org, so they sum to the org baseline apart from floating point, rounding
    and any floor at 0. Org bands are allocated to Directors in proportion to
    each Director's baseline so the bands reconcile exactly. Each Director's
    independently computed bands are kept as reference columns.
    """
    fc = cfg["forecast"]
    min_trend, mape_cap, basis = int(fc["min_months_for_trend"]), float(fc["mape_cap"]), fc["spike_ratio_basis"]
    win = daily[daily["month"].isin(fit_months)]
    piv_b = win.pivot_table(index="director", columns="month", values="baseline", aggfunc="sum", fill_value=0.0)
    piv_s = win.pivot_table(index="director", columns="month", values="spike", aggfunc="sum", fill_value=0.0)
    piv_b = piv_b.reindex(columns=fit_months, fill_value=0.0)
    piv_s = piv_s.reindex(index=piv_b.index, columns=fit_months, fill_value=0.0)

    rows = []
    for director in piv_b.index:
        y = piv_b.loc[director].to_numpy()
        sf = forecast_series(y, x, xf, min_trend, mape_cap)
        ratio = _spike_ratio(piv_b.loc[director], piv_s.loc[director], basis)
        for i, m in enumerate(future):
            rows.append(
                {
                    "month": m,
                    "director": director,
                    "baseline_forecast": sf.baseline[i],
                    "method": sf.method,
                    "independent_lower_band": sf.baseline[i] * (1 - (sf.mape or 0.0)),
                    "independent_upper_band": sf.baseline[i] * (1 + ratio),
                }
            )
    director = pd.DataFrame(rows)
    if director.empty:
        return director, pd.DataFrame()

    sums = director.groupby("month")["baseline_forecast"].transform("sum")
    org_i = org.set_index("month")
    share = director["baseline_forecast"] / sums.where(sums != 0)
    n_dirs = director.groupby("month")["director"].transform("count")
    share = share.fillna(1.0 / n_dirs)
    director["lower_band"] = director["month"].map(org_i["lower_band"]) * share
    director["upper_band"] = director["month"].map(org_i["upper_band"]) * share
    director["share_of_baseline"] = share
    director = director[
        ["month", "director", "method", "lower_band", "baseline_forecast", "upper_band",
         "share_of_baseline", "independent_lower_band", "independent_upper_band"]
    ].sort_values(["month", "baseline_forecast"], ascending=[True, False]).reset_index(drop=True)

    recon_rows = []
    for m in future:
        sub = director[director["month"] == m]
        o = org_i.loc[m]
        rec = {"month": m}
        for col in ("baseline_forecast", "lower_band", "upper_band"):
            dir_sum = float(sub[col].sum())
            dir_sum_rounded = float(sub[col].round(2).sum())
            org_rounded = round(float(o[col]), 2)
            rec[f"org_{col}"] = float(o[col])
            rec[f"director_sum_{col}"] = dir_sum
            rec[f"unrounded_diff_{col}"] = float(o[col]) - dir_sum
            rec[f"rounding_diff_{col}"] = round(org_rounded - dir_sum_rounded, 2) + 0.0
        recon_rows.append(rec)
    recon = pd.DataFrame(recon_rows)
    max_diff = recon[[c for c in recon.columns if c.startswith("rounding_diff")]].abs().to_numpy().max()
    if max_diff > 0:
        notes.append(
            f"Director totals differ from the org total by at most ${max_diff:,.2f} after rounding "
            "each Director to cents. See the reconciliation table on the Forecast sheet."
        )
    unrounded = recon["unrounded_diff_baseline_forecast"].abs().max()
    if unrounded > 0.005:
        notes.append(
            f"Director baseline forecasts differ from the org by ${unrounded:,.2f} before rounding, "
            "because at least one Director trend was floored at 0."
        )
    return director, recon


# ============================================================================
# finops/quality.py
# Data quality checks reported on the Data_Quality sheet.
# ============================================================================

from typing import Any

import pandas as pd

DUPLICATE_KEY: list[str] = ["date", "user_id", "model", "sku", "repository"]


def rows_by_month(df: pd.DataFrame) -> pd.DataFrame:
    """Row count, net cost and distinct users per month."""
    return (
        df.groupby("month", as_index=False)
        .agg(rows=("month", "size"), net_cost=("net_amount", "sum"), users=("username", "nunique"))
        .sort_values("month")
    )


def missing_days(df: pd.DataFrame, data_start: str) -> pd.DataFrame:
    """Calendar days with no usage rows org-wide, per month.

    The first month is checked from the data start date. The last month in the
    data is checked only up to the latest date present.
    """
    rows = []
    if df.empty:
        return pd.DataFrame(columns=["month", "expected_days", "days_with_data", "missing_day_count", "missing_dates"])
    start = pd.Timestamp(data_start)
    max_date = df["date"].max()
    present = set(df["date"].dt.normalize())
    for month in sorted(df["month"].unique()):
        p = pd.Period(month, "M")
        lo = max(p.start_time.normalize(), start)
        hi = min(p.end_time.normalize(), max_date)
        days = pd.date_range(lo, hi, freq="D")
        miss = [d for d in days if d not in present]
        rows.append(
            {
                "month": month,
                "expected_days": len(days),
                "days_with_data": len(days) - len(miss),
                "missing_day_count": len(miss),
                "missing_dates": ", ".join(d.strftime("%Y-%m-%d") for d in miss),
            }
        )
    return pd.DataFrame(rows)


def duplicates(df: pd.DataFrame) -> tuple[int, int, pd.DataFrame]:
    """Duplicate rows on date + user_id + model + sku + repository.

    Returns (rows in duplicate groups, extra rows beyond the first, top groups).
    Duplicates are reported only, never dropped.
    """
    key = df[DUPLICATE_KEY].astype("string").fillna("")
    in_group = key.duplicated(keep=False)
    extra = int(key.duplicated(keep="first").sum())
    groups = (
        df[in_group]
        .assign(**{c: key[c] for c in DUPLICATE_KEY})
        .groupby(DUPLICATE_KEY, as_index=False)
        .agg(rows=("net_amount", "size"), net_cost=("net_amount", "sum"))
        .sort_values("rows", ascending=False)
        .head(50)
    )
    return int(in_group.sum()), extra, groups


def unmapped(df: pd.DataFrame, cfg: dict[str, Any]) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Users and cost centers with any organizational field set to Unallocated."""
    sub = df[df["is_unallocated"]]
    users = (
        sub.groupby("username", as_index=False)
        .agg(net_cost=("net_amount", "sum"), rows=("net_amount", "size"),
             cost_center_name=("cost_center_name", lambda s: "; ".join(sorted(set(map(str, s))))))
        .sort_values("net_cost", ascending=False)
    )
    ccs = (
        sub.groupby("cost_center_name", as_index=False)
        .agg(net_cost=("net_amount", "sum"), rows=("net_amount", "size"), users=("username", "nunique"))
        .sort_values("net_cost", ascending=False)
    )
    return users, ccs


def blank_usernames(df: pd.DataFrame, cfg: dict[str, Any]) -> pd.DataFrame:
    """Rows with a blank username, by month."""
    blank = df["username"] == cfg["labels"]["unknown_user"]
    out = (df.assign(_blank=blank).groupby("month", as_index=False)
           .agg(rows=("_blank", "size"), blank_username_rows=("_blank", "sum")))
    out["blank_username_rows"] = out["blank_username_rows"].astype(int)
    out["blank_username_share"] = out["blank_username_rows"] / out["rows"]
    return out.sort_values("month").reset_index(drop=True)


def build_quality(df: pd.DataFrame, stats: dict[str, Any], excluded: pd.DataFrame, cfg: dict[str, Any],
                  source_quality: dict[str, pd.DataFrame] | None = None) -> dict[str, pd.DataFrame]:
    """Build the Data_Quality tables and a checks summary, plus the loader's source tables."""
    unalloc = cfg["labels"]["unallocated"]
    dup_rows, dup_extra, dup_groups = duplicates(df)
    users_un, cc_un = unmapped(df, cfg)
    md = missing_days(df, cfg["data_start_date"])
    net_gt_gross = df["net_amount"] > df["gross_amount"] + 1e-9
    director_unalloc = df["director"] == unalloc
    pre_min = stats.get("pre_start_min_date")
    checks = [
        ("Input rows", stats["input_rows"], ""),
        ("Rows after date guard and as-of cutoff", stats["rows_after_guard"], ""),
        ("Rows excluded by date guard (before data_start_date)", stats["pre_start_rows"],
         f"data_start_date {cfg['data_start_date']}" + (f"; earliest excluded {pre_min.date()}" if pre_min is not None else "")),
        ("Rows excluded after as-of date", stats["after_as_of_rows"], ""),
        ("Rows excluded with unparseable date", stats["invalid_date_rows"], ""),
        ("Duplicate rows (in duplicate groups)", dup_rows, "key: " + " + ".join(DUPLICATE_KEY) + "; reported, not dropped"),
        ("Duplicate rows (extra beyond first)", dup_extra, ""),
    ]
    for col, n in stats["null_amounts"].items():
        checks.append((f"Null or non-numeric {col} (set to 0)", n, ""))
    for col, n in stats["negative_amounts"].items():
        checks.append((f"Negative {col}", n, ""))
    checks += [
        ("Rows where net_amount > gross_amount", int(net_gt_gross.sum()), f"net excess ${(df.loc[net_gt_gross, 'net_amount'] - df.loc[net_gt_gross, 'gross_amount']).sum():,.2f}"),
        ("Rows with non-zero aic_quantity or aic_gross_amount", stats["aic_nonzero_rows"], "aic_* columns are ignored"),
        ("Rows with any org field Unallocated", int(df["is_unallocated"].sum()), f"net ${df.loc[df['is_unallocated'], 'net_amount'].sum():,.2f}"),
        ("Net cost with Director Unallocated", round(float(df.loc[director_unalloc, "net_amount"].sum()), 2), ""),
        ("Unmapped users", len(users_un), ""),
        ("Unmapped cost centers", len(cc_un), ""),
        ("Months with missing days", int((md["missing_day_count"] > 0).sum()) if len(md) else 0, ""),
        ("Missing input columns", len(stats["missing_columns"]), ", ".join(stats["missing_columns"])),
    ]
    summary = pd.DataFrame(checks, columns=["check", "value", "detail"], dtype=object)
    mapping_sources = (
        df.groupby("mapping_source", as_index=False)
        .agg(rows=("net_amount", "size"), net_cost=("net_amount", "sum"))
    )
    excl = (
        excluded.groupby("exclusion_reason", as_index=False).size().rename(columns={"size": "rows"})
        if len(excluded) else pd.DataFrame(columns=["exclusion_reason", "rows"])
    )
    return {
        "dq_checks": summary,
        "dq_rows_by_month": rows_by_month(df),
        "dq_excluded_rows": excl,
        "dq_missing_days": md,
        "dq_duplicate_groups": dup_groups,
        "dq_director_mapping_source": mapping_sources,
        "dq_unmapped_users": users_un,
        "dq_unmapped_cost_centers": cc_un,
        **(source_quality or {}),
        "dq_blank_username_by_month": blank_usernames(df, cfg),
    }


# ============================================================================
# finops/readout.py
# Shared report inputs, number formatting, headline figures and plain-language text.
# ============================================================================

from dataclasses import dataclass
from typing import Any

import numpy as np
import pandas as pd


@dataclass
class ReportInputs:
    """Everything the report writer needs."""

    showback: dict[str, pd.DataFrame]
    tokenomics: dict[str, pd.DataFrame]
    unit_economics: dict[str, Any]
    quality: dict[str, pd.DataFrame]
    forecast: ForecastResult
    cfg: dict[str, Any]
    as_of: str
    source: str
    data_window: tuple[str, str]
    usage: pd.DataFrame


def fmt_usd(v: float | None) -> str:
    if v is None or pd.isna(v):
        return "n/a"
    v = round(float(v), 2) + 0.0
    sign = "-" if v < 0 else ""
    return f"{sign}${abs(v):,.2f}"


def fmt_pct(v: float | None, signed: bool = False) -> str:
    if v is None or pd.isna(v):
        return "n/a"
    return f"{v:+.1%}" if signed else f"{v:.1%}"


# ---------------------------------------------------------------- headline numbers

def headline(inp: ReportInputs) -> dict[str, Any]:
    """Key figures shared by the Summary sheet and the PDF summary page."""
    org = inp.showback["org_monthly"]
    usage = inp.usage
    unalloc_label = inp.cfg["labels"]["unallocated"]
    comp = org[org["complete_month"]]
    latest = comp.iloc[-1] if len(comp) else None
    prior = comp.iloc[-2] if len(comp) >= 2 else None
    total_net = float(usage["net_amount"].sum())
    total_gross = float(usage["gross_amount"].sum())
    by_dir = usage.groupby("director")["net_amount"].sum().sort_values(ascending=False)
    top5 = by_dir.head(5)
    un_mask = usage["director"] == unalloc_label
    return {
        "total_net": total_net,
        "total_gross": total_gross,
        "rate_efficiency": total_net / total_gross if total_gross else np.nan,
        "total_credits": float(usage["quantity"].sum()),
        "latest_month": latest["month"] if latest is not None else None,
        "latest_net": float(latest["net_cost"]) if latest is not None else None,
        "prior_month": prior["month"] if prior is not None else None,
        "prior_net": float(prior["net_cost"]) if prior is not None else None,
        "mom_usd": float(latest["net_cost"] - prior["net_cost"]) if prior is not None else None,
        "mom_pct": float((latest["net_cost"] - prior["net_cost"]) / prior["net_cost"])
        if prior is not None and prior["net_cost"] else None,
        "top5_directors": pd.DataFrame(
            {"director": top5.index, "net_cost": top5.values, "share_of_net_cost": top5.values / total_net if total_net else np.nan}
        ),
        "unallocated_net": float(usage.loc[un_mask, "net_amount"].sum()),
        "unallocated_share": float(usage.loc[un_mask, "net_amount"].sum()) / total_net if total_net else np.nan,
        "unallocated_users": int(usage.loc[un_mask, "username"].nunique()),
        "unallocated_cost_centers": int(usage.loc[un_mask, "cost_center_name"].nunique()),
        "partial_months": list(org.loc[~org["complete_month"], "month"]),
        **model_headline(inp),
        **unallocated_monthly_headline(inp, latest["month"] if latest is not None else None),
        **unit_headline(inp),
    }


def _top_model(by_model: pd.DataFrame, month: str | None, blank: str) -> dict[str, Any] | None:
    """Model with the most AI credits in month, ignoring rows with no model (seats and other SKUs)."""
    if month is None:
        return None
    rows = by_model[(by_model["month"] == month) & (by_model["model"] != blank) & (by_model["credits"] > 0)]
    if rows.empty:
        return None
    top = rows.sort_values(["credits", "net_cost"], ascending=False).iloc[0]
    month_credits = float(rows["credits"].sum())
    return {
        "month": month,
        "model": str(top["model"]),
        "credits": float(top["credits"]),
        "net": float(top["net_cost"]),
        "credit_share": float(top["credits"]) / month_credits if month_credits else np.nan,
    }


def model_headline(inp: ReportInputs) -> dict[str, Any]:
    """Most used model (by AI credits) for the latest month in the data and the latest complete month.

    The latest month in the data is month to date when it is a partial month.
    """
    by_model = inp.showback["by_model"]
    blank = inp.cfg["labels"]["blank"]
    months = sorted(by_model["month"].unique())
    complete = sorted(by_model.loc[by_model["complete_month"], "month"].unique())
    current = months[-1] if months else None
    return {
        "top_model_current": _top_model(by_model, current, blank),
        "top_model_current_is_partial": bool(current is not None and current not in complete),
        "top_model_complete": _top_model(by_model, complete[-1] if complete else None, blank),
    }


def unallocated_monthly_headline(inp: ReportInputs, month: str | None) -> dict[str, Any]:
    """Net spend with Director Unallocated in the latest complete month."""
    if month is None:
        return {"unallocated_month": None, "unallocated_month_net": None, "unallocated_month_share": None}
    sd = inp.showback["showback_director"]
    unalloc = inp.cfg["labels"]["unallocated"]
    month_rows = sd[sd["month"] == month]
    net = float(month_rows.loc[month_rows["director"] == unalloc, "net_cost"].sum())
    total = float(month_rows["net_cost"].sum())
    return {"unallocated_month": month, "unallocated_month_net": net,
            "unallocated_month_share": net / total if total else np.nan}


def model_sentence(m: dict[str, Any] | None, partial: bool = False) -> str:
    """One line for a most used model entry, for example 'Model X: $2,400.00 net, 12,000 credits (41.0% of credits)'."""
    if m is None:
        return "n/a"
    to_date = " to date" if partial else ""
    return (f"{m['model']}: {fmt_usd(m['net'])} net{to_date}, {m['credits']:,.0f} credits "
            f"({fmt_pct(m['credit_share'])} of AI credits)")


def _latest_complete(df: pd.DataFrame) -> pd.Series | None:
    if df.empty:
        return None
    comp = df[df["complete_month"]] if "complete_month" in df else df
    return comp.iloc[-1] if len(comp) else None


def unit_headline(inp: ReportInputs) -> dict[str, Any]:
    """Unit economics figures for the latest complete month."""
    ue = inp.unit_economics
    drivers = ue["drivers_org"]
    d = drivers.iloc[-1] if len(drivers) else None
    uc = _latest_complete(ue["user_cost_org"])
    q = _latest_complete(ue["quota_org"])
    ss = ue["substitution_summary"]
    shares = inp.cfg["unit_economics"]["shift_shares"]
    mid = f"{round(float(sorted(shares)[len(shares) // 2]) * 100):d}%"
    sub = ss[ss["shift_share"] == mid]
    return {
        "driver_row": d,
        "driver_sentence": driver_sentence(d),
        "user_cost_month": uc["month"] if uc is not None else None,
        "user_cost_p50": float(uc["cost_per_user_p50"]) if uc is not None else None,
        "user_cost_p90": float(uc["cost_per_user_p90"]) if uc is not None else None,
        "user_cost_mean": float(uc["cost_per_user_mean"]) if uc is not None else None,
        "quota_month": q["month"] if q is not None else None,
        "quota_users": int(q["active_billable_users_usage_count"]) if q is not None else 0,
        "quota_over_users": int(q["users_over_100pct_of_quota"]) if q is not None else 0,
        "quota_under_half_users": int(q["users_under_25pct_of_quota"] + q["users_25_to_50pct_of_quota"]) if q is not None else 0,
        "quota_unused_value": float(q["unused_included_value_usd"]) if q is not None else None,
        "quota_used_share": float(q["quota_used_share"]) if q is not None else None,
        "substitution_share": mid,
        "substitution_monthly": float(sub["monthly_savings_usd"].iloc[0]) if len(sub) else None,
        "substitution_annual": float(sub["annualized_savings_usd"].iloc[0]) if len(sub) else None,
        "substitution_mode": ue["substitution_mode"],
    }


def ordinal(v: float) -> str:
    """Format a percentile number as an ordinal, for example 85 -> 85th."""
    n = round(v, 1)
    txt = f"{n:g}"
    if n != int(n):
        return f"{txt}th"
    n = int(n)
    suffix = "th" if 10 <= n % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
    return f"{n}{suffix}"


def method_sentences(fr: ForecastResult) -> list[str]:
    """Plain-language description of the forecast run."""
    p = fr.params
    if p.get("method") == "none":
        return list(fr.notes)
    method = (
        "a flat average run rate (fallback: fewer than "
        f"{p['min_months_for_trend']} complete months)"
        if p["method"] == METHOD_FLAT
        else "a simple linear trend on the monthly baseline"
    )
    s = [
        f"Caps use the {ordinal(p['percentile'] * 100)} percentile of each user's daily net cost over active days in "
        f"{p['fit_months']} (lookback: {p['lookback_months']}). {p['users_capped']} users were capped; "
        f"{p['users_uncapped_low_activity']} users had fewer than {p['min_active_days']} active days and were not capped.",
        f"The baseline forecast uses {method}, fitted on complete months only. "
        f"Partial months excluded from fitting: {p['partial_months_excluded_from_fit']}.",
        f"Upper band adds the mean monthly spike ratio ({p['spike_ratio_basis']} basis) of {p['spike_ratio']:.1%}.",
    ]
    if p["mape_holdout"] is not None:
        s.append(
            f"Lower band subtracts the holdout MAPE of {p['mape_holdout']:.1%} (refit on months before "
            f"{p['holdout_month']} using {p['holdout_method']}, predicted {fmt_usd(p['holdout_predicted_baseline'])} "
            f"vs actual baseline {fmt_usd(p['holdout_actual_baseline'])})."
        )
    s.extend(fr.notes)
    return s


def _top_model_label(m: dict[str, Any] | None, partial: bool) -> str:
    month = m["month"] if m else "n/a"
    return f"Most used model, month to date ({month})" if partial else f"Most used model, latest month ({month})"


def summary_table(inp: ReportInputs, h: dict[str, Any]) -> pd.DataFrame:
    fr = inp.forecast
    rows = [
        ("As-of date", inp.as_of),
        ("Data source", inp.source),
        ("Data window", f"{inp.data_window[0]} to {inp.data_window[1]}"),
        ("Partial months", ", ".join(h["partial_months"]) or "none"),
        ("Total net spend (window)", fmt_usd(h["total_net"])),
        ("Total gross spend (window, list price)", fmt_usd(h["total_gross"])),
        ("Rate efficiency (window)", fmt_pct(h["rate_efficiency"])),
        ("Total AI credits (window)", f"{h['total_credits']:,.0f}"),
        ("Latest complete month", h["latest_month"] or "none"),
        ("Latest complete month net spend", fmt_usd(h["latest_net"])),
        ("Month-over-month change (USD)", fmt_usd(h["mom_usd"])),
        ("Month-over-month change (%)", fmt_pct(h["mom_pct"], signed=True)),
        (_top_model_label(h["top_model_current"], h["top_model_current_is_partial"]),
         model_sentence(h["top_model_current"], h["top_model_current_is_partial"])),
        (f"Most used model, latest complete month ({h['latest_month'] or 'n/a'})", model_sentence(h["top_model_complete"])),
        ("Forecast method", fr.params.get("method", "none")),
        ("What drove the latest change", h["driver_sentence"]),
        (f"Net cost per user, median / P90 ({h['user_cost_month'] or 'n/a'})",
         f"{fmt_usd(h['user_cost_p50'])} / {fmt_usd(h['user_cost_p90'])}"),
        (f"Users over their included credits ({h['quota_month'] or 'n/a'})", f"{h['quota_over_users']:,} of {h['quota_users']:,}"),
        (f"Users under half of their included credits ({h['quota_month'] or 'n/a'})",
         f"{h['quota_under_half_users']:,} of {h['quota_users']:,}"),
        (f"Value of unused included credits ({h['quota_month'] or 'n/a'})", fmt_usd(h["quota_unused_value"])),
        (f"Model substitution savings at {h['substitution_share']} shift, annualized "
         f"({'configured pairs' if h['substitution_mode'] == 'configured' else 'illustrative, cheapest model'})",
         fmt_usd(h["substitution_annual"])),
        ("Unallocated net spend (Director)", fmt_usd(h["unallocated_net"])),
        ("Unallocated share of net spend", fmt_pct(h["unallocated_share"])),
        (f"Unallocated net spend, latest complete month ({h['unallocated_month'] or 'n/a'})",
         f"{fmt_usd(h['unallocated_month_net'])} ({fmt_pct(h['unallocated_month_share'])} of that month)"
         if h["unallocated_month"] else "n/a"),
    ]
    return pd.DataFrame(rows, columns=["metric", "value"])


# ============================================================================
# finops/workbook.py
# Write the Excel workbook.
# ============================================================================

from pathlib import Path
from typing import Any

import pandas as pd
from openpyxl.styles import Font
from openpyxl.utils import get_column_letter


# Loader tables added below the existing Data_Quality tables, in this order.
SOURCE_TABLES: list[tuple[str, str]] = [
    ("dq_source", "Data source"),
    ("dq_source_exports", "API exports used (one per report type and month)"),
    ("dq_rows_by_source", "Rows by source"),
    ("dq_blank_username_by_month", "Rows with blank username by month"),
    ("dq_ai_reconciliation", "AI consumption net_amount by month: detailed vs ai_credit export"),
    ("dq_source_columns_added_blank", "Input columns missing from the source export (added blank)"),
    ("dq_source_unmapped_columns", "Source columns not mapped to any input column (not used)"),
    ("dq_source_date_parse_failures", "Source date values that could not be parsed"),
]
CURRENCY_FMT = '"$"#,##0.00'
INT_FMT = "#,##0"
PCT_FMT = "0.0%"
RATIO_FMT = "0.00"
RATE_FMT = '"$"#,##0.0000'


def _number_format(col: str) -> str | None:
    c = col.lower()
    if c in ("month", "period") or "rank" in c:
        return None
    if c.endswith("_pct") or c.endswith("_share") or c.startswith("share") or c in (
        "rate_efficiency", "cache_hit_ratio", "top_users_share", "top_repos_share", "spike_ratio",
        "share_of_baseline", "share_of_net_cost",
    ):
        return PCT_FMT
    if c in ("output_to_input_ratio", "p90_to_median_ratio") or "credits_per_1k_tokens" in c:
        return RATIO_FMT
    if "cost_per_credit" in c:
        return RATE_FMT
    if any(k in c for k in ("cost", "usd", "amount", "band", "forecast", "baseline", "spike", "overage_exposure",
                             "actual", "diff", "per_1m", "per_active")):
        return CURRENCY_FMT
    if any(k in c for k in ("credits", "tokens", "input", "output", "cache", "rows", "users", "count", "days")):
        return INT_FMT
    return None


def _write_tables(writer: pd.ExcelWriter, sheet: str, tables: list[tuple[str, pd.DataFrame]], notes: list[str] | None = None) -> None:
    """Write titled tables stacked vertically on one sheet and format them."""
    row = 0
    title_rows: list[int] = []
    header_rows: list[tuple[int, list[str]]] = []
    pd.DataFrame().to_excel(writer, sheet_name=sheet, index=False)
    ws = writer.sheets[sheet]
    for note in notes or []:
        ws.cell(row=row + 1, column=1, value=note).font = Font(italic=True, color="666666")
        row += 1
    if notes:
        row += 1
    for title, df in tables:
        ws.cell(row=row + 1, column=1, value=title)
        title_rows.append(row + 1)
        out = df if len(df.columns) else pd.DataFrame({"note": ["No rows"]})
        if out.empty:
            out = pd.DataFrame([{c: None for c in out.columns}])
        out.to_excel(writer, sheet_name=sheet, startrow=row + 1, index=False)
        header_rows.append((row + 2, list(out.columns)))
        for j, col in enumerate(out.columns, start=1):
            fmt = _number_format(str(col))
            if fmt:
                for r in range(row + 3, row + 3 + len(out)):
                    ws.cell(row=r, column=j).number_format = fmt
        row += len(out) + 4
    for r in title_rows:
        ws.cell(row=r, column=1).font = Font(bold=True, size=12)
    for r, cols in header_rows:
        for j in range(1, len(cols) + 1):
            ws.cell(row=r, column=j).font = Font(bold=True)
    widths: dict[int, int] = {}
    for r in ws.iter_rows():
        for c in r:
            if c.value is not None and c.row not in title_rows and not (notes and c.row <= len(notes)):
                widths[c.column] = max(widths.get(c.column, 0), min(len(str(c.value)), 60))
    for j, w in widths.items():
        ws.column_dimensions[get_column_letter(j)].width = max(10, w + 2)
    if len(tables) == 1:
        ws.freeze_panes = ws.cell(row=header_rows[0][0] + 1, column=1)


def write_excel(inp: ReportInputs, path: Path, h: dict[str, Any]) -> None:
    """Write copilot_finops_report.xlsx with all required sheets."""
    sb, tk, dq, fr = inp.showback, inp.tokenomics, inp.quality, inp.forecast
    usage_note = ["Active billable users is a usage count: distinct users with usage rows in the month. It is not an adoption metric."]
    forecast_params = pd.DataFrame([(k, str(v)) for k, v in fr.params.items()], columns=["parameter", "value"])
    with pd.ExcelWriter(path, engine="openpyxl") as writer:
        _write_tables(writer, "Summary", [
            ("Headline", summary_table(inp, h)),
            ("Forecast (standard usage baseline with bands)", fr.org),
            ("Top 5 Directors by net spend", h["top5_directors"]),
            ("Organization total by month", sb["org_monthly"]),
        ], notes=[P85_INTERPRETATION] + usage_note)
        ue = inp.unit_economics
        driver_notes = [DRIVER_METHOD, "Pairs of consecutive complete months only.", h["driver_sentence"]]
        _write_tables(writer, "Spend_Drivers", [
            ("Organization: change in net spend by driver", ue["drivers_org"]),
            ("By Director: change in net spend by driver", ue["drivers_director"]),
        ], notes=driver_notes)
        _write_tables(writer, "Showback_Director", [("Showback by Director", sb["showback_director"])], usage_note)
        _write_tables(writer, "Showback_Department", [("Showback by Department", sb["showback_department"])], usage_note)
        _write_tables(writer, "Showback_CostCenter", [("Showback by Cost_Center_Clean", sb["showback_cost_center"])], usage_note)
        _write_tables(writer, "Users", [(f"Top {inp.cfg['showback']['top_n_users']} users by window net cost", sb["users_top_n"])], usage_note)
        _write_tables(writer, "Models", [
            ("By model", sb["by_model"]), ("By SKU", sb["by_sku"]), ("By product", sb["by_product"]),
        ], usage_note)
        _write_tables(writer, "Repos_Clients", [
            ("By repository", sb["by_repository"]), ("By app_client_id (workload)", sb["by_app_client"]),
        ], usage_note)
        _write_tables(writer, "Tokenomics", [
            ("Tokenomics by model and month", tk["tokenomics_model_month"]),
            ("Tokenomics by model (whole window)", tk["tokenomics_model_window"]),
            ("Spend concentration", tk["concentration"]),
            ("Top repositories (whole window)", tk["top_repositories"]),
        ])
        sub_note = (
            "Target models come from unit_economics.substitutions in config."
            if ue["substitution_mode"] == "configured" else
            "Illustrative upper bound: no unit_economics.substitutions are configured, so every model is compared "
            "with the cheapest model in the data by net cost per 1M tokens. That assumes the cheaper model can do "
            "the same work."
        )
        _write_tables(writer, "Unit_Economics", [
            ("Net cost per active user: distribution by month", ue["user_cost_org"]),
            ("Net cost per active user: distribution by Director and month", ue["user_cost_director"]),
            ("Included credit (quota) utilization by month", ue["quota_org"]),
            ("Included credit (quota) utilization by Director and month", ue["quota_director"]),
            ("Model substitution savings: latest complete month by shift share", ue["substitution_summary"]),
            ("Model substitution savings by month and model", ue["substitution"]),
        ], notes=[
            "Cost per user percentiles use each active user's net cost in the month. Partial months are flagged "
            "with complete_month = False and run low.",
            "Quota utilization = AI credits used / total_monthly_quota per user-month. A user-month counts under "
            "the Director with the most net spend that month. Unused included credits are valued at the average "
            "net cost per credit; that value is an indicator of unused capacity, not a refund.",
            sub_note,
        ])
        _write_tables(writer, "Forecast", [
            ("Method", pd.DataFrame({"description": method_sentences(fr)})),
            ("Parameters", forecast_params),
            ("Org forecast", fr.org),
            ("History: actual, standard baseline and spike by month", fr.history),
            ("Director forecast (bands allocated from org)", fr.director),
            ("Reconciliation: Director totals vs org total", fr.reconciliation),
        ], notes=[P85_INTERPRETATION])
        _write_tables(writer, "Data_Quality", [
            ("Checks", dq["dq_checks"]),
            ("Row counts by month", dq["dq_rows_by_month"]),
            ("Excluded rows", dq["dq_excluded_rows"]),
            ("Months with missing days", dq["dq_missing_days"]),
            ("Duplicate groups (top 50)", dq["dq_duplicate_groups"]),
            ("Director mapping source", dq["dq_director_mapping_source"]),
            ("Unmapped users", dq["dq_unmapped_users"]),
            ("Unmapped cost centers", dq["dq_unmapped_cost_centers"]),
            *[(title, dq[key]) for key, title in SOURCE_TABLES if key in dq],
        ])
        _write_tables(writer, "Assumptions", [("Assumptions", assumptions_table(inp.cfg))])


# ============================================================================
# finops/visuals.py
# Write the PDF readout: summary, forecast, unit economics, and monthly visuals for every category.
#
# Each category page shows net cost by month as stacked bars (largest members
# plus Other) with the same numbers in a table underneath. Rate measures
# (cost per 1M tokens, cache hit ratio, concentration shares) are lines, since
# they do not add up across members.
# ============================================================================

import logging
import textwrap
from pathlib import Path
from typing import Any, Callable

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402
from matplotlib.backends.backend_pdf import PdfPages  # noqa: E402
from matplotlib.ticker import FuncFormatter, PercentFormatter  # noqa: E402


log = logging.getLogger(__name__)

PAGE = (11, 8.5)
# Reference categorical palette, light surface, fixed slot order. Other is neutral gray.
SERIES = ["#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2"]
OTHER = "#a8a8a8"
TEXT, TEXT_2, GRID, SURFACE = "#191919", "#666666", "#e6e6e6", "#ffffff"
HEADER_FILL = "#f2f2f2"
TOP_K = len(SERIES)

# Category pages: (title, column in the usage frame, Excel sheet with the full table).
CATEGORIES: list[tuple[str, str, str]] = [
    ("Director", "director", "Showback_Director"),
    ("Department", "department", "Showback_Department"),
    ("Cost center", "cost_center_clean", "Showback_CostCenter"),
    ("User", "username", "Users"),
    ("Model", "model", "Models"),
    ("SKU", "sku", "Models"),
    ("Repository", "repository", "Repos_Clients"),
    ("Workload (app_client_id)", "workload", "Repos_Clients"),
]


# ---------------------------------------------------------------- formatting

def _usd_tick(v: float, _pos: int = 0) -> str:
    if v == 0:
        return "$0"
    return f"${v:,.2f}" if abs(v) < 10 else f"${v:,.0f}"


def _short_usd(v: float) -> str:
    a = abs(v)
    if a >= 1e6:
        return f"${v / 1e6:,.1f}M"
    if a >= 1e4:
        return f"${v / 1e3:,.1f}K"
    if a >= 10:
        return f"${v:,.0f}"
    return f"${v:,.2f}"


def _short_count(v: float) -> str:
    a = abs(v)
    for div, suffix in ((1e9, "B"), (1e6, "M"), (1e3, "K")):
        if a >= div:
            return f"{v / div:,.1f}{suffix}"
    return f"{v:,.0f}"


def _truncate(s: Any, n: int = 30) -> str:
    s = str(s)
    return s if len(s) <= n else s[: n - 3] + "..."


# ---------------------------------------------------------------- page scaffolding

class Pdf:
    """Thin wrapper over PdfPages that adds a header and footer to every page."""

    def __init__(self, path: Path, inp: ReportInputs) -> None:
        self.pages = PdfPages(path)
        self.inp = inp
        self.n = 0
        self.failed: list[str] = []
        meta = self.pages.infodict()
        meta["Title"] = "GitHub Copilot FinOps Readout"
        meta["Subject"] = f"Usage cost as of {inp.as_of}"

    def page(self, title: str, subtitle: str = "") -> plt.Figure:
        fig = plt.figure(figsize=PAGE)
        fig.text(0.04, 0.955, title, fontsize=16, color=TEXT, weight="bold", va="top")
        if subtitle:
            if "\n" not in subtitle:
                subtitle = "\n".join(_wrap_lines(subtitle, 150))
            fig.text(0.04, 0.915, subtitle, fontsize=9.5, color=TEXT_2, va="top")
        return fig

    def save(self, fig: plt.Figure) -> None:
        self.n += 1
        w = self.inp.data_window
        fig.text(0.04, 0.02, f"GitHub Copilot FinOps Readout | As of {self.inp.as_of} | Data {w[0]} to {w[1]} | "
                 "Usage cost only (net_amount)", fontsize=7.5, color=TEXT_2)
        fig.text(0.96, 0.02, f"Page {self.n}", fontsize=7.5, color=TEXT_2, ha="right")
        self.pages.savefig(fig)
        plt.close(fig)

    def close(self) -> None:
        self.pages.close()


def _style_axes(ax: plt.Axes, grid_axis: str = "y") -> None:
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    for side in ("left", "bottom"):
        ax.spines[side].set_color(GRID)
    ax.tick_params(colors=TEXT_2, labelsize=8.5)
    ax.grid(axis=grid_axis, color=GRID, linewidth=0.8)
    ax.set_axisbelow(True)


def _draw_table(fig: plt.Figure, left: float, top: float, width: float, df: pd.DataFrame, row_h: float = 0.028,
                font: float = 7.5, first_col_width: float = 0.2, col_widths: list[float] | None = None,
                bold_last: bool = False) -> float:
    """Draw df as a table whose top-left corner is (left, top). Returns the table's bottom y."""
    height = row_h * (len(df) + 1)
    ax = fig.add_axes([left, top - height, width, height])
    ax.axis("off")
    if df.empty:
        ax.text(0, 0.5, "No rows", fontsize=9, color=TEXT_2)
        return top - height
    n_cols = len(df.columns)
    if col_widths is None:
        other_w = (1 - first_col_width) / max(1, n_cols - 1)
        col_widths = [first_col_width] + [other_w] * (n_cols - 1)
    tbl = ax.table(cellText=df.astype(str).values.tolist(), colLabels=[str(c) for c in df.columns],
                   colWidths=col_widths, bbox=[0, 0, 1, 1], cellLoc="right")
    tbl.auto_set_font_size(False)
    tbl.set_fontsize(font)
    for (r, c), cell in tbl.get_celld().items():
        cell.set_edgecolor(GRID)
        cell.set_linewidth(0.5)
        if c == 0:
            cell._loc = "left"
            cell.set_text_props(ha="left")
        if r == 0:
            cell.set_facecolor(HEADER_FILL)
            cell.set_text_props(weight="bold", color=TEXT)
        elif bold_last and r == len(df):
            cell.set_text_props(weight="bold")
    return top - height


def _wrap_lines(text: str, width: int) -> list[str]:
    return textwrap.wrap(text, width=width) or [""]


def _footnote(fig: plt.Figure, text: str, y: float = 0.075, max_lines: int = 3) -> None:
    fig.text(0.04, y, "\n".join(_wrap_lines(text, 190)[:max_lines]), fontsize=7, color=TEXT_2, va="top")


# ---------------------------------------------------------------- data shaping

def _month_labels(months: list[str], partial: set[str]) -> list[str]:
    return [f"{m}\n(partial)" if m in partial else m for m in months]


def _window_months(inp: ReportInputs) -> list[str]:
    months = sorted(inp.usage["month"].unique())
    max_m = int(inp.cfg.get("pdf", {}).get("max_months", 12))
    return months[-max_m:]


def _top_pivot(usage: pd.DataFrame, key: str, months: list[str], value: str = "net_amount",
               top_k: int = TOP_K) -> pd.DataFrame:
    """Members x months of value, largest top_k members kept and the rest folded into Other."""
    sub = usage[usage["month"].isin(months)]
    piv = sub.pivot_table(index=key, columns="month", values=value, aggfunc="sum", fill_value=0.0)
    piv = piv.reindex(columns=months, fill_value=0.0)
    piv = piv.loc[piv.sum(axis=1).sort_values(ascending=False).index]
    if len(piv) > top_k + 1:
        head, tail = piv.iloc[:top_k], piv.iloc[top_k:]
        other = pd.DataFrame([tail.sum()], index=[f"Other ({len(tail)})"])
        piv = pd.concat([head, other])
    return piv


def _money_table(piv: pd.DataFrame, label: str, total: bool = True, fmt: Callable[[float], str] = fmt_usd) -> pd.DataFrame:
    t = piv.copy()
    t["Window total"] = t.sum(axis=1)
    if total:
        t.loc["Total"] = t.sum()
    out = t.map(fmt)
    out.insert(0, label, [_truncate(i) for i in t.index])
    return out.reset_index(drop=True)


# ---------------------------------------------------------------- chart primitives

def _stacked_bars(ax: plt.Axes, piv: pd.DataFrame, partial: set[str], value_fmt: Callable[[float], str],
                  label_totals: bool = True) -> None:
    months = list(piv.columns)
    x = np.arange(len(months))
    bottom = np.zeros(len(months))
    alphas = np.array([0.5 if m in partial else 1.0 for m in months])
    for i, (name, row) in enumerate(piv.iterrows()):
        color = OTHER if str(name).startswith("Other (") else SERIES[i % len(SERIES)]
        vals = row.to_numpy(dtype=float)
        bars = ax.bar(x, vals, bottom=bottom, width=0.62, color=color, edgecolor=SURFACE, linewidth=1.0,
                      label=_truncate(name, 34))
        for b, a in zip(bars, alphas):
            b.set_alpha(a)
        bottom += vals
    for xi, tot in zip(x, bottom if label_totals else []):
        ax.annotate(value_fmt(tot), (xi, tot), textcoords="offset points", xytext=(0, 3), ha="center",
                    fontsize=8, color=TEXT)
    ax.set_xticks(x)
    ax.set_xticklabels(_month_labels(months, partial))
    ax.set_ylim(0, max(bottom.max() * 1.12, 1e-9))


def _lines(ax: plt.Axes, piv: pd.DataFrame, partial: set[str]) -> None:
    months = list(piv.columns)
    x = np.arange(len(months))
    for i, (name, row) in enumerate(piv.iterrows()):
        color = OTHER if str(name).startswith("Other (") else SERIES[i % len(SERIES)]
        ax.plot(x, row.to_numpy(dtype=float), color=color, linewidth=2, marker="o", markersize=5,
                label=_truncate(name, 34))
    ax.set_xticks(x)
    ax.set_xticklabels(_month_labels(months, partial))


def _legend_right(ax: plt.Axes) -> None:
    ax.legend(frameon=False, fontsize=8, loc="upper left", bbox_to_anchor=(1.01, 1.0))


# ---------------------------------------------------------------- pages

def page_summary(pdf: Pdf, h: dict[str, Any]) -> None:
    inp, fr = pdf.inp, pdf.inp.forecast
    fig = pdf.page("GitHub Copilot FinOps Readout",
                   f"As of {inp.as_of}. Data window {inp.data_window[0]} to {inp.data_window[1]}. "
                   "Usage cost only (net_amount); seat and license cost is not included.")
    y = 0.86

    def line(text: str, size: float = 9.5, bold: bool = False, color: str = TEXT, width: int = 150,
             x: float = 0.04) -> None:
        nonlocal y
        for ln in _wrap_lines(text, width):
            fig.text(x, y, ln, fontsize=size, weight="bold" if bold else "normal", color=color, va="top")
            y -= 0.022 if size < 11 else 0.03

    line("Total spend", 12, True)
    line(f"Total net spend in window: {fmt_usd(h['total_net'])} (gross {fmt_usd(h['total_gross'])}, "
         f"rate efficiency {fmt_pct(h['rate_efficiency'])})")
    if h["latest_month"]:
        mom = (f"; change vs {h['prior_month']}: {fmt_usd(h['mom_usd'])} ({fmt_pct(h['mom_pct'], signed=True)})"
               if h["prior_month"] else "; month-over-month change n/a (fewer than 2 complete months)")
        line(f"Latest complete month {h['latest_month']}: {fmt_usd(h['latest_net'])}{mom}")
    if h["partial_months"]:
        line(f"Partial month(s) not counted as complete: {', '.join(h['partial_months'])}")
    cur, comp = h["top_model_current"], h["top_model_complete"]
    if cur is not None:
        when = "month to date" if h["top_model_current_is_partial"] else "latest month"
        line(f"Most used model, {when} ({cur['month']}): "
             f"{model_sentence(cur, h['top_model_current_is_partial'])}.")
    if comp is not None and (cur is None or comp["month"] != cur["month"]):
        line(f"Most used model, latest complete month ({comp['month']}): {model_sentence(comp)}.")
    y -= 0.01
    line("Unit economics", 12, True)
    line(h["driver_sentence"])
    if h["user_cost_month"]:
        line(f"Net cost per active user in {h['user_cost_month']}: median {fmt_usd(h['user_cost_p50'])}, "
             f"P90 {fmt_usd(h['user_cost_p90'])}, mean {fmt_usd(h['user_cost_mean'])}.")
    if h["quota_month"]:
        line(f"Included credits in {h['quota_month']}: {h['quota_over_users']:,} of {h['quota_users']:,} users went over; "
             f"{h['quota_under_half_users']:,} used less than half. Unused included credits worth "
             f"{fmt_usd(h['quota_unused_value'])}.")
    if h["substitution_annual"] is not None:
        kind = "configured swaps" if h["substitution_mode"] == "configured" else "illustrative, cheapest model"
        line(f"Moving {h['substitution_share']} of tokens to cheaper models would save about "
             f"{fmt_usd(h['substitution_monthly'])} a month ({fmt_usd(h['substitution_annual'])} a year; {kind}).")
    y -= 0.01
    line("3-month forecast (standard usage baseline)", 12, True)
    if fr.org.empty:
        line("No forecast produced. " + " ".join(fr.notes))
    else:
        t = pd.DataFrame({
            "Month": fr.org["month"],
            "Lower band": fr.org["lower_band"].map(fmt_usd),
            "Baseline forecast": fr.org["baseline_forecast"].map(fmt_usd),
            "Upper band": fr.org["upper_band"].map(fmt_usd),
            "Actual to date": fr.org["actual_to_date"].map(lambda v: fmt_usd(v) if pd.notna(v) else ""),
        })
        t.loc[len(t)] = ["3-month total", fmt_usd(fr.org["lower_band"].sum()),
                         fmt_usd(fr.org["baseline_forecast"].sum()), fmt_usd(fr.org["upper_band"].sum()), ""]
        y = _draw_table(fig, 0.04, y, 0.6, t, row_h=0.03, font=8.5, first_col_width=0.2, bold_last=True) - 0.03
    y_right = y
    line("Top 5 Directors by spend", 12, True)
    td = h["top5_directors"]
    t = pd.DataFrame({"Director": td["director"].map(_truncate), "Net spend": td["net_cost"].map(fmt_usd),
                      "Share": td["share_of_net_cost"].map(fmt_pct)})
    y = _draw_table(fig, 0.04, y, 0.45, t, row_h=0.03, font=8.5, first_col_width=0.5) - 0.03
    line("Unallocated spend", 12, True)
    line(f"{fmt_usd(h['unallocated_net'])} ({fmt_pct(h['unallocated_share'])} of net spend) has Director Unallocated, "
         f"across {h['unallocated_users']} user(s) and {h['unallocated_cost_centers']} cost center(s). "
         "See the Data_Quality sheet for the lists.")
    if h["unallocated_month"]:
        line(f"In the latest complete month ({h['unallocated_month']}): {fmt_usd(h['unallocated_month_net'])} "
             f"({fmt_pct(h['unallocated_month_share'])} of that month's net spend).")
    # Right-hand column beside the Top 5 Directors table, so the page does not run into the footer.
    y = y_right
    line("Standard usage interpretation", 12, True, x=0.55)
    line(P85_INTERPRETATION, color=TEXT_2, width=72, x=0.55)
    pdf.save(fig)


def page_org_forecast(pdf: Pdf) -> None:
    inp, fr = pdf.inp, pdf.inp.forecast
    fig = pdf.page("Monthly net spend and 3-month forecast",
                   "Standard usage baseline (each user-day capped at the user's percentile) with forecast bands. "
                   "Partial months show actual to date and are not used for fitting.")
    ax = fig.add_axes([0.07, 0.47, 0.7, 0.38])
    _style_axes(ax)
    hist = fr.history
    comp, part = hist[hist["complete_month"]], hist[~hist["complete_month"]]
    months_all = sorted(set(hist["month"]) | set(fr.org["month"] if not fr.org.empty else []))
    pos = {m: i for i, m in enumerate(months_all)}
    xc = [pos[m] for m in comp["month"]]
    ax.plot(xc, comp["actual_net_cost"], color=SERIES[0], linewidth=2, marker="o", markersize=5, label="Actual net spend")
    ax.plot(xc, comp["baseline"], color=SERIES[1], linewidth=2, marker="o", markersize=5, label="Standard usage baseline")
    if len(part):
        ax.plot([pos[m] for m in part["month"]], part["actual_net_cost"], linestyle="none", marker="o", markersize=7,
                markerfacecolor=SURFACE, markeredgecolor=SERIES[0], markeredgewidth=2, label="Partial month actual to date")
    if not fr.org.empty and len(comp):
        anchor = comp.iloc[-1]
        xf = [pos[m] for m in fr.org["month"]]
        ax.plot([pos[anchor["month"]], *xf], [anchor["baseline"], *fr.org["baseline_forecast"]], color=SERIES[1],
                linewidth=2, linestyle="--", marker="o", markersize=5, label="Baseline forecast")
        ax.fill_between(xf, fr.org["lower_band"], fr.org["upper_band"], color=SERIES[1], alpha=0.15, linewidth=0,
                        label="Forecast band (lower to upper)")
    ax.set_xticks(range(len(months_all)))
    ax.set_xticklabels(_month_labels(months_all, set(part["month"])))
    ax.yaxis.set_major_formatter(FuncFormatter(_usd_tick))
    ax.set_ylim(bottom=0)
    _legend_right(ax)

    rows: dict[str, dict[str, str]] = {}
    for _, r in hist.iterrows():
        rows[r["month"]] = {"Actual net spend": fmt_usd(r["actual_net_cost"]), "Standard baseline": fmt_usd(r["baseline"]),
                            "Spike": fmt_usd(r["spike"])}
    for _, r in fr.org.iterrows():
        rows.setdefault(r["month"], {}).update({"Lower band": fmt_usd(r["lower_band"]),
                                                "Baseline forecast": fmt_usd(r["baseline_forecast"]),
                                                "Upper band": fmt_usd(r["upper_band"])})
    order = ["Actual net spend", "Standard baseline", "Spike", "Lower band", "Baseline forecast", "Upper band"]
    t = pd.DataFrame({m: [rows[m].get(k, "") for k in order] for m in months_all})
    t.insert(0, "Measure", order)
    _draw_table(fig, 0.04, 0.39, 0.92, t, first_col_width=0.14)
    notes = " ".join(method_sentences(fr)[:3])
    for i, ln in enumerate(_wrap_lines(notes, 175)[:3]):
        fig.text(0.04, 0.10 - i * 0.02, ln, fontsize=7.5, color=TEXT_2, va="top")
    pdf.save(fig)


def page_director_forecast(pdf: Pdf) -> None:
    fr = pdf.inp.forecast
    if fr.director.empty:
        return
    fig = pdf.page("Forecast by Director",
                   "Director baseline forecasts use the same method as the org and add up to it. "
                   "The whiskers show the org lower and upper band on each month's total.")
    piv = fr.director.pivot_table(index="director", columns="month", values="baseline_forecast", aggfunc="sum")
    piv = piv.loc[piv.sum(axis=1).sort_values(ascending=False).index]
    if len(piv) > TOP_K + 1:
        piv = pd.concat([piv.iloc[:TOP_K], pd.DataFrame([piv.iloc[TOP_K:].sum()], index=[f"Other ({len(piv) - TOP_K})"])])
    ax = fig.add_axes([0.07, 0.47, 0.7, 0.38])
    _style_axes(ax)
    _stacked_bars(ax, piv, set(), _short_usd, label_totals=False)
    org = fr.org.set_index("month").loc[list(piv.columns)]
    x = np.arange(len(piv.columns))
    # Centre the whiskers on the org baseline. The Director bars are rounded to cents, so their sum can sit a
    # cent away from the org figures; clipping keeps whisker lengths >= 0, which matplotlib requires.
    mid = org["baseline_forecast"].to_numpy(dtype=float)
    low = np.clip(mid - org["lower_band"].to_numpy(dtype=float), 0, None)
    high = np.clip(org["upper_band"].to_numpy(dtype=float) - mid, 0, None)
    ax.errorbar(x, mid, yerr=[low, high], fmt="none", ecolor=TEXT_2, elinewidth=1.2, capsize=6)
    ax.set_ylim(0, max(org["upper_band"].max() * 1.12, 1e-9))
    ax.yaxis.set_major_formatter(FuncFormatter(_usd_tick))
    _legend_right(ax)
    t = _money_table(piv, "Director", fmt=fmt_usd)
    for name, col in (("Org lower band", "lower_band"), ("Org upper band", "upper_band")):
        vals = list(org[col].map(fmt_usd)) + [fmt_usd(org[col].sum())]
        t.loc[len(t)] = [name, *vals]
    _draw_table(fig, 0.04, 0.39, 0.92, t)
    pdf.save(fig)


# ---------------------------------------------------------------- unit economics pages

INCREASE, DECREASE, TOTAL = SERIES[1], SERIES[0], "#4d4d4d"
DRIVER_SHORT = {"change_from_users_usd": "Users", "change_from_usage_volume_usd": "Volume",
                "change_from_model_mix_usd": "Model mix", "change_from_rate_usd": "Rate"}
# Ordered magnitude bands use one hue from light to dark; no quota is neutral gray.
QUOTA_COLORS = ["#c6dbf5", "#86b2ea", "#3f86dc", "#1a5aa6"]


def _signed_usd(v: float) -> str:
    return ("+" if v >= 0 else "-") + _short_usd(abs(v))


def page_spend_drivers(pdf: Pdf, h: dict[str, Any], months: list[str]) -> None:
    d = pdf.inp.unit_economics["drivers_org"]
    d = d[d["month"].isin(months)]
    fig = pdf.page("What drove the change in net spend", h["driver_sentence"])
    if d.empty:
        fig.text(0.04, 0.8, "Spend drivers need at least two consecutive complete months.", fontsize=10, color=TEXT_2)
        pdf.save(fig)
        return
    last = d.iloc[-1]
    ax = fig.add_axes([0.07, 0.5, 0.7, 0.33])
    _style_axes(ax)
    labels = [last["prior_month"], *[DRIVER_LABELS[c] for c in DRIVER_COLS], last["month"]]
    steps = [float(last[c]) for c in DRIVER_COLS]
    run = float(last["prior_net_cost"])
    ax.bar(0, run, width=0.6, color=TOTAL, edgecolor=SURFACE)
    ax.annotate(_short_usd(run), (0, run), textcoords="offset points", xytext=(0, 3), ha="center", fontsize=8.5)
    for i, v in enumerate(steps, start=1):
        bottom = run if v >= 0 else run + v
        ax.bar(i, abs(v), bottom=bottom, width=0.6, color=INCREASE if v >= 0 else DECREASE, edgecolor=SURFACE)
        ax.plot([i - 1.3, i + 0.3], [run, run], color=TEXT_2, linewidth=0.6, linestyle=":")
        run += v
        ax.annotate(_signed_usd(v), (i, max(run, run - v)), textcoords="offset points", xytext=(0, 3), ha="center",
                    fontsize=8.5)
    ax.bar(len(labels) - 1, run, width=0.6, color=TOTAL, edgecolor=SURFACE)
    ax.annotate(_short_usd(run), (len(labels) - 1, run), textcoords="offset points", xytext=(0, 3), ha="center",
                fontsize=8.5)
    ax.set_xticks(range(len(labels)))
    ax.set_xticklabels(labels)
    ax.yaxis.set_major_formatter(FuncFormatter(_usd_tick))
    lo = min(float(last["prior_net_cost"]), float(last["net_cost"]))
    ax.set_ylim(0, max(float(last["prior_net_cost"]), float(last["net_cost"]), lo + sum(max(s, 0) for s in steps)) * 1.15)
    handles = [plt.Rectangle((0, 0), 1, 1, color=c) for c in (TOTAL, INCREASE, DECREASE)]
    ax.legend(handles, ["Month total", "Increase", "Decrease"], frameon=False, fontsize=8, loc="upper left",
              bbox_to_anchor=(1.01, 1.0))

    t = pd.DataFrame({"Measure": [
        "Prior month net spend", "Active users", "Usage volume per user", "Model mix", "Rate per credit",
        "Net spend", "Change", "Active billable users (usage count)", "Tokens per user", "AI credits per 1K tokens",
        "Net cost per credit"]})
    for _, r in d.iterrows():
        t[r["month"]] = [fmt_usd(r["prior_net_cost"]), *[fmt_usd(r[c]) for c in DRIVER_COLS], fmt_usd(r["net_cost"]),
                         fmt_usd(r["change_usd"]), f"{int(r[USERS_COL]):,}", _short_count(r["tokens_per_user"]),
                         f"{r['credits_per_1k_tokens']:.3f}", f"${r['cost_per_credit']:.4f}"]
    bottom = _draw_table(fig, 0.04, 0.44, 0.92, t, row_h=0.025, first_col_width=0.2)
    _footnote(fig, DRIVER_METHOD, y=bottom - 0.012, max_lines=5)
    pdf.save(fig)


def page_director_drivers(pdf: Pdf) -> None:
    dd = pdf.inp.unit_economics["drivers_director"]
    if dd.empty:
        return
    cur = dd[dd["month"] == dd["month"].max()].copy()
    cur["_abs"] = cur["change_usd"].abs()
    cur = cur.sort_values("_abs", ascending=False)
    if len(cur) > TOP_K + 1:
        head, tail = cur.iloc[:TOP_K], cur.iloc[TOP_K:]
        other = tail[["prior_net_cost", "net_cost", "change_usd", *DRIVER_COLS, f"prior_{USERS_COL}", USERS_COL]].sum()
        other["director"] = f"Other ({len(tail)})"
        cur = pd.concat([head, other.to_frame().T], ignore_index=True)
    cur = cur.iloc[::-1].reset_index(drop=True)
    prior, month = dd["prior_month"].max(), dd["month"].max()
    fig = pdf.page(f"Spend drivers by Director, {prior} to {month}",
                   "Bars split each Director's change into the four drivers; the dot is the net change. "
                   "Full history on the Spend_Drivers sheet.")
    ax = fig.add_axes([0.2, 0.47, 0.57, 0.38])
    _style_axes(ax, grid_axis="x")
    y = np.arange(len(cur))
    pos, neg = np.zeros(len(cur)), np.zeros(len(cur))
    for i, c in enumerate(DRIVER_COLS):
        vals = cur[c].astype(float).to_numpy()
        left = np.where(vals >= 0, pos, neg)
        ax.barh(y, vals, left=left, height=0.6, color=SERIES[i], edgecolor=SURFACE, linewidth=1.0, label=DRIVER_LABELS[c])
        pos += np.where(vals >= 0, vals, 0)
        neg += np.where(vals < 0, vals, 0)
    ax.plot(cur["change_usd"].astype(float), y, linestyle="none", marker="o", markersize=7, markerfacecolor=TEXT,
            markeredgecolor=SURFACE, markeredgewidth=1.5, label="Net change")
    ax.axvline(0, color=TEXT_2, linewidth=0.8)
    ch = cur["change_usd"].astype(float).to_numpy()
    lo, hi = min(neg.min(), ch.min(), 0.0), max(pos.max(), ch.max(), 0.0)
    pad = (hi - lo) * 0.06 or 1.0
    ax.set_xlim(lo - pad, hi + pad)
    ax.set_yticks(y)
    ax.set_yticklabels([_truncate(n, 28) for n in cur["director"]])
    ax.xaxis.set_major_formatter(FuncFormatter(lambda v, _p: _signed_usd(v) if v else "$0"))
    _legend_right(ax)
    t = cur.iloc[::-1]
    table = pd.DataFrame({
        "Director": [_truncate(n) for n in t["director"]],
        prior: t["prior_net_cost"].map(fmt_usd), month: t["net_cost"].map(fmt_usd), "Change": t["change_usd"].map(fmt_usd),
        **{DRIVER_SHORT[c]: t[c].map(fmt_usd) for c in DRIVER_COLS},
        "Active users": [f"{int(a):,} to {int(b):,}" for a, b in zip(t[f"prior_{USERS_COL}"], t[USERS_COL])],
    })
    _draw_table(fig, 0.04, 0.39, 0.92, table, first_col_width=0.16)
    _footnote(fig, "Users, Volume, Model mix and Rate are the four drivers of the change. A user who moves between "
              "Directors counts as a new user in the new Director, so Director user effects need not add up to the "
              "org user effect. Changes add up exactly.")
    pdf.save(fig)


def page_user_cost(pdf: Pdf, months: list[str]) -> None:
    uc = pdf.inp.unit_economics["user_cost_org"]
    uc = uc[uc["month"].isin(months) & uc["complete_month"]].set_index("month")
    fig = pdf.page("Net cost per active user: the spread behind the average",
                   "Each active user's net cost in the month. Complete months only. Director detail on the "
                   "Unit_Economics sheet.")
    if uc.empty:
        fig.text(0.04, 0.8, "No complete months yet.", fontsize=10, color=TEXT_2)
        pdf.save(fig)
        return
    measures = [("Median (P50)", "cost_per_user_p50"), ("P75", "cost_per_user_p75"), ("P90", "cost_per_user_p90"),
                ("Mean", "cost_per_user_mean")]
    piv = pd.DataFrame({label: uc[col] for label, col in measures}).T
    ax = fig.add_axes([0.07, 0.47, 0.68, 0.38])
    _style_axes(ax)
    _lines(ax, piv, set())
    ax.yaxis.set_major_formatter(FuncFormatter(_usd_tick))
    ax.set_ylim(bottom=0)
    _legend_right(ax)
    rows = [("Active billable users (usage count)", USERS_COL, lambda v: f"{int(v):,}"),
            ("Mean", "cost_per_user_mean", fmt_usd), ("Median (P50)", "cost_per_user_p50", fmt_usd),
            ("P75", "cost_per_user_p75", fmt_usd), ("P90", "cost_per_user_p90", fmt_usd),
            ("P99", "cost_per_user_p99", fmt_usd), ("Max", "cost_per_user_max", fmt_usd),
            ("P90 / median", "p90_to_median_ratio", lambda v: f"{v:.2f}x" if pd.notna(v) else "n/a")]
    t = pd.DataFrame({"Measure": [r[0] for r in rows],
                      **{m: [f(uc.loc[m, col]) for _, col, f in rows] for m in uc.index}})
    _draw_table(fig, 0.04, 0.39, 0.92, t, first_col_width=0.22)
    pdf.save(fig)


def page_quota(pdf: Pdf, months: list[str], partial: set[str]) -> None:
    q = pdf.inp.unit_economics["quota_org"]
    q = q[q["month"].isin(months)].set_index("month").reindex(months)
    fig = pdf.page("Included credit (quota) utilization by month",
                   "Active users by share of their total_monthly_quota used. Unused included credits are valued at "
                   "the average net cost per credit, as an indicator of unused capacity.")
    labels = [label for _c, label, _lo, _hi in QUOTA_BANDS]
    piv = pd.DataFrame({label: q[col].fillna(0) for col, label, _lo, _hi in QUOTA_BANDS}).T
    if q[NO_QUOTA_COL].fillna(0).sum():
        piv.loc["No quota"] = q[NO_QUOTA_COL].fillna(0)
    ax = fig.add_axes([0.07, 0.47, 0.68, 0.38])
    _style_axes(ax)
    x = np.arange(len(months))
    bottom = np.zeros(len(months))
    alphas = [0.5 if m in partial else 1.0 for m in months]
    for i, (name, row) in enumerate(piv.iterrows()):
        color = QUOTA_COLORS[i] if i < len(QUOTA_COLORS) else OTHER
        bars = ax.bar(x, row.to_numpy(dtype=float), bottom=bottom, width=0.62, color=color, edgecolor=SURFACE,
                      linewidth=1.0, label=name)
        for b, a in zip(bars, alphas):
            b.set_alpha(a)
        bottom += row.to_numpy(dtype=float)
    ax.set_xticks(x)
    ax.set_xticklabels(_month_labels(months, partial))
    ax.set_ylabel("Active users", color=TEXT_2, fontsize=8.5)
    ax.set_ylim(0, max(bottom.max() * 1.1, 1))
    handles, names = ax.get_legend_handles_labels()
    ax.legend(handles[::-1], names[::-1], frameon=False, fontsize=8, loc="upper left", bbox_to_anchor=(1.01, 1.0),
              title="Share of quota used", title_fontsize=8)
    t = pd.DataFrame({"Measure": [*[f"Users {lab.lower()}" for lab in labels], "Included credits",
                                  "Share of included credits used", "Unused included credits",
                                  "Value of unused included credits", "Credits over quota"]})
    for m, r in q.iterrows():
        if pd.isna(r[USERS_COL]):
            t[m] = ""
            continue
        t[m] = [*[f"{int(r[c]):,}" for c, *_ in QUOTA_BANDS], f"{r['included_credits']:,.0f}",
                fmt_pct(r["quota_used_share"]), f"{r['unused_included_credits']:,.0f}",
                fmt_usd(r["unused_included_value_usd"]), f"{r['overage_credits']:,.0f}"]
    _draw_table(fig, 0.04, 0.39, 0.92, t, first_col_width=0.22)
    if partial & set(months):
        _footnote(fig, "Partial months are shown lighter; their unused credits will fall as the month fills.")
    pdf.save(fig)


def page_substitution(pdf: Pdf, h: dict[str, Any]) -> None:
    ue = pdf.inp.unit_economics
    sub, summ = ue["substitution"], ue["substitution_summary"]
    configured = ue["substitution_mode"] == "configured"
    caveat = ("Target models come from unit_economics.substitutions in config." if configured else
              "Illustrative upper bound: every model is compared with the cheapest model in the data by net cost "
              "per 1M tokens. Set unit_economics.substitutions in config to name realistic swaps.")
    fig = pdf.page("Model substitution savings", caveat)
    if sub.empty:
        fig.text(0.04, 0.8, "No model is more expensive per 1M tokens than its target, or no complete month exists.",
                 fontsize=10, color=TEXT_2)
        pdf.save(fig)
        return
    latest = sub["month"].max()
    last = sub[sub["month"] == latest].sort_values("savings_full_shift_usd")
    share_cols = [c for c in sub.columns if c.startswith("savings_at_")]
    share_labels = [c.split("_")[2].replace("pct", "%") for c in share_cols]
    ax = fig.add_axes([0.2, 0.5, 0.57, 0.33])
    _style_axes(ax, grid_axis="x")
    y = np.arange(len(last))
    hgt = 0.8 / len(share_cols)
    for i, (c, lab) in enumerate(zip(share_cols, share_labels)):
        ax.barh(y - 0.4 + hgt * (i + 0.5), last[c], height=hgt, color=QUOTA_COLORS[1 + i % 3], edgecolor=SURFACE,
                label=f"{lab} of tokens moved")
    ax.set_yticks(y)
    ax.set_yticklabels([f"{_truncate(m, 22)} to {_truncate(t, 16)}" for m, t in zip(last["model"], last["target_model"])],
                       fontsize=8)
    ax.xaxis.set_major_formatter(FuncFormatter(_usd_tick))
    handles, names = ax.get_legend_handles_labels()
    ax.legend(handles[::-1], names[::-1], frameon=False, fontsize=8, loc="upper left", bbox_to_anchor=(1.01, 1.0),
              title=f"Monthly savings, {latest}", title_fontsize=8)
    t = last.iloc[::-1]
    table = pd.DataFrame({
        "Model": [_truncate(m, 24) for m in t["model"]], "Target": [_truncate(m, 20) for m in t["target_model"]],
        "Tokens": t["total_tokens"].map(_short_count), "Net cost": t["net_cost"].map(fmt_usd),
        "Cost / 1M": t["cost_per_1m_tokens"].map(fmt_usd), "Target / 1M": t["target_cost_per_1m_tokens"].map(fmt_usd),
        **{f"Save at {lab}": t[c].map(fmt_usd) for c, lab in zip(share_cols, share_labels)},
    })
    tot = ["Total per month", "", _short_count(t["total_tokens"].sum()), fmt_usd(t["net_cost"].sum()), "", "",
           *[fmt_usd(t[c].sum()) for c in share_cols]]
    ann = ["Annualized (x12)", "", "", "", "", "", *[fmt_usd(t[c].sum() * 12) for c in share_cols]]
    table.loc[len(table)] = tot
    table.loc[len(table)] = ann
    _draw_table(fig, 0.04, 0.42, 0.92, table, first_col_width=0.16, bold_last=True)
    _footnote(fig, "savings = tokens x (model cost per 1M - target cost per 1M) / 1,000,000 x share moved. Target cost "
              "per 1M tokens is taken over all complete months. Assumes the target model does the same work with the "
              "same tokens.")
    pdf.save(fig)


def page_category(pdf: Pdf, title: str, key: str, sheet: str, months: list[str], partial: set[str]) -> None:
    usage = pdf.inp.usage
    piv = _top_pivot(usage, key, months)
    n_members = usage[key].nunique()
    shown = f"top {TOP_K} plus Other" if n_members > TOP_K + 1 else f"all {n_members}"
    note = " Partial months are shown lighter." if partial & set(months) else ""
    fig = pdf.page(f"Net spend by {title} by month",
                   f"{n_members} value(s); showing {shown}, ranked by net spend over the months shown. "
                   f"Full detail on the {sheet} sheet.{note}")
    ax = fig.add_axes([0.07, 0.47, 0.68, 0.38])
    _style_axes(ax)
    _stacked_bars(ax, piv, partial, _short_usd)
    ax.yaxis.set_major_formatter(FuncFormatter(_usd_tick))
    _legend_right(ax)

    users = usage[usage["month"].isin(months)].groupby("month")["username"].nunique().reindex(months)
    t = _money_table(piv, title)
    t.loc[len(t)] = ["Active billable users (usage count)", *[f"{int(v):,}" for v in users.fillna(0)],
                     f"{usage[usage['month'].isin(months)]['username'].nunique():,}"]
    _draw_table(fig, 0.04, 0.39, 0.92, t)
    pdf.save(fig)


def _mom_label(month: str, total: float, prior: float | None, partial: set[str]) -> str:
    """Second label line over a product bar: MoM percent, MTD for a partial month, blank without a prior month."""
    if month in partial:
        return "MTD"
    if prior is None:
        return ""
    if prior == 0:
        return "new" if total else ""
    return f"{(total - prior) / prior:+.1%}"


def page_product_mom(pdf: Pdf, months: list[str], partial: set[str]) -> None:
    """Month-over-month net spend by product, stacked, with the MoM change over each bar."""
    usage = pdf.inp.usage
    piv = _top_pivot(usage, "product", months)
    n_members = usage["product"].nunique()
    shown = f"top {TOP_K} plus Other" if n_members > TOP_K + 1 else f"all {n_members}"
    # Prior month totals come from the full data, so the first month shown still gets a MoM change.
    all_totals = usage.groupby("month")["net_amount"].sum()
    totals = piv.sum(axis=0)
    priors: list[float | None] = []
    for m in months:
        prev = (pd.Period(m, "M") - 1).strftime("%Y-%m")
        priors.append(float(all_totals[prev]) if prev in all_totals.index else None)
    note = (" The partial month is shown lighter and labelled MTD (month to date); it is not compared."
            if partial & set(months) else "")
    fig = pdf.page("Month-over-month net spend by product",
                   f"{n_members} product(s); showing {shown}. Each bar is the month's total net spend, stacked by "
                   f"product, with the change from the prior month above it.{note} Full detail on the Models sheet.")
    ax = fig.add_axes([0.07, 0.47, 0.68, 0.38])
    _style_axes(ax)
    _stacked_bars(ax, piv, partial, _short_usd, label_totals=False)
    for xi, (m, tot, prior) in enumerate(zip(months, totals, priors)):
        mom = _mom_label(m, float(tot), prior, partial)
        ax.annotate(_short_usd(float(tot)) + (f"\n{mom}" if mom else ""), (xi, float(tot)),
                    textcoords="offset points", xytext=(0, 3), ha="center", va="bottom", fontsize=8, color=TEXT)
    ax.set_ylim(0, max(float(totals.max()) * 1.22, 1e-9))
    ax.yaxis.set_major_formatter(FuncFormatter(_usd_tick))
    _legend_right(ax)

    t = _money_table(piv, "Product")
    mom_usd, mom_pct = [], []
    for m, tot, prior in zip(months, totals, priors):
        if m in partial:
            mom_usd.append("MTD")
            mom_pct.append("MTD")
        elif prior is None:
            mom_usd.append("")
            mom_pct.append("")
        else:
            mom_usd.append(fmt_usd(float(tot) - prior))
            mom_pct.append(fmt_pct((float(tot) - prior) / prior, signed=True) if prior else "")
    t.loc[len(t)] = ["MoM change (USD)", *mom_usd, ""]
    t.loc[len(t)] = ["MoM change (%)", *mom_pct, ""]
    _draw_table(fig, 0.04, 0.39, 0.92, t)
    pdf.save(fig)


def page_tokens(pdf: Pdf, months: list[str], partial: set[str]) -> None:
    inp = pdf.inp
    tk = inp.tokenomics["tokenomics_model_month"]
    tk = tk[tk["month"].isin(months)]
    top_models = (tk.groupby("model")["net_cost"].sum().sort_values(ascending=False).head(TOP_K).index)

    # Cost per 1M tokens by model (lines, rates do not stack).
    fig = pdf.page("Net cost per 1M tokens by model by month",
                   f"All token types (input, output, cache read and write, image). Top {min(TOP_K, len(top_models))} "
                   "models by net spend. Full detail on the Tokenomics sheet.")
    piv = tk[tk["model"].isin(top_models)].pivot_table(index="model", columns="month", values="cost_per_1m_tokens")
    piv = piv.reindex(index=top_models, columns=months)
    ax = fig.add_axes([0.07, 0.47, 0.68, 0.38])
    _style_axes(ax)
    _lines(ax, piv, partial)
    ax.yaxis.set_major_formatter(FuncFormatter(_usd_tick))
    ax.set_ylim(bottom=0)
    _legend_right(ax)
    t = piv.map(lambda v: fmt_usd(v) if pd.notna(v) else "")
    window = inp.tokenomics["tokenomics_model_window"].set_index("model")["cost_per_1m_tokens"]
    t["Window"] = [fmt_usd(window.get(m)) for m in t.index]
    t.insert(0, "Model", [_truncate(m) for m in t.index])
    _draw_table(fig, 0.04, 0.39, 0.92, t.reset_index(drop=True))
    pdf.save(fig)

    # Token volume by type by month (stacked bars).
    fig = pdf.page("Token volume by type by month",
                   "Sum of tokens across all models. Cache hit ratio = cache_read / (input + cache_read).")
    types = {"Input": "input", "Output": "output", "Cache read": "cache_read", "Cache write": "cache_write",
             "Image": "image_tokens"}
    by_m = tk.groupby("month")[list(types.values())].sum().reindex(months, fill_value=0)
    piv = pd.DataFrame({label: by_m[col] for label, col in types.items()}).T
    ax = fig.add_axes([0.07, 0.47, 0.68, 0.38])
    _style_axes(ax)
    _stacked_bars(ax, piv, partial, _short_count)
    ax.yaxis.set_major_formatter(FuncFormatter(lambda v, _p: _short_count(v)))
    _legend_right(ax)
    t = _money_table(piv, "Token type", fmt=lambda v: f"{v:,.0f}")
    hit = safe_div(by_m["cache_read"], by_m["input"] + by_m["cache_read"])
    t.loc[len(t)] = ["Cache hit ratio", *[fmt_pct(v) for v in hit],
                     fmt_pct(safe_div(by_m["cache_read"].sum(), by_m["input"].sum() + by_m["cache_read"].sum()))]
    _draw_table(fig, 0.04, 0.39, 0.92, t, first_col_width=0.16)
    pdf.save(fig)

    # Cache hit ratio by model (lines).
    fig = pdf.page("Cache hit ratio by model by month", "cache_read / (input + cache_read). Higher means more prompt reuse.")
    piv = tk[tk["model"].isin(top_models)].pivot_table(index="model", columns="month", values="cache_hit_ratio")
    piv = piv.reindex(index=top_models, columns=months)
    ax = fig.add_axes([0.07, 0.47, 0.68, 0.38])
    _style_axes(ax)
    _lines(ax, piv, partial)
    ax.yaxis.set_major_formatter(PercentFormatter(1.0, decimals=0))
    ax.set_ylim(0, 1)
    _legend_right(ax)
    t = piv.map(lambda v: fmt_pct(v) if pd.notna(v) else "")
    t.insert(0, "Model", [_truncate(m) for m in t.index])
    _draw_table(fig, 0.04, 0.39, 0.92, t.reset_index(drop=True))
    pdf.save(fig)


def page_concentration(pdf: Pdf, months: list[str], partial: set[str]) -> None:
    inp = pdf.inp
    c = inp.tokenomics["concentration"]
    cc = inp.cfg["concentration"]
    m = c[c["period"].isin(months)].set_index("period").reindex(months)
    fig = pdf.page("Spend concentration by month",
                   f"Share of net spend from the top {cc['top_user_share']:.0%} of active billable users and from the "
                   f"top {cc['top_repos']} repositories.")
    piv = pd.DataFrame({f"Top {cc['top_user_share']:.0%} of users": m["top_users_share"],
                        f"Top {cc['top_repos']} repositories": m["top_repos_share"]}).T
    ax = fig.add_axes([0.07, 0.47, 0.68, 0.38])
    _style_axes(ax)
    _lines(ax, piv, partial)
    ax.yaxis.set_major_formatter(PercentFormatter(1.0, decimals=0))
    ax.set_ylim(0, 1)
    _legend_right(ax)
    t = pd.DataFrame({
        "Measure": ["Net spend", "Active billable users (usage count)", "Top users counted",
                    f"Top {cc['top_user_share']:.0%} users share", f"Top {cc['top_repos']} repos share"],
        **{mo: [fmt_usd(r["net_cost"]), f"{int(r['active_billable_users_usage_count']):,}", f"{int(r['top_user_count']):,}",
                fmt_pct(r["top_users_share"]), fmt_pct(r["top_repos_share"])] for mo, r in m.iterrows()},
    })
    _draw_table(fig, 0.04, 0.39, 0.92, t, first_col_width=0.22)
    fig.text(0.04, 0.10, "Top repositories over the whole window: " + _truncate(c.iloc[0]["top_repos"], 170),
             fontsize=7.5, color=TEXT_2, va="top")
    pdf.save(fig)


def page_quality(pdf: Pdf) -> None:
    dq = pdf.inp.quality
    fig = pdf.page("Data quality", "Counts from the Data_Quality sheet. Duplicates are reported, not dropped.")
    checks = dq["dq_checks"].copy()
    checks["value"] = checks["value"].map(lambda v: f"{v:,.2f}" if isinstance(v, float) and not float(v).is_integer() else f"{int(v):,}")
    checks["detail"] = checks["detail"].map(lambda s: _truncate(s, 46))
    checks.columns = ["Check", "Value", "Detail"]
    _draw_table(fig, 0.04, 0.88, 0.62, checks, row_h=0.0355, font=7, col_widths=[0.47, 0.1, 0.43])
    rbm = dq["dq_rows_by_month"].merge(dq["dq_missing_days"][["month", "missing_day_count"]], on="month", how="left")
    t = pd.DataFrame({"Month": rbm["month"], "Rows": rbm["rows"].map(lambda v: f"{v:,}"),
                      "Net cost": rbm["net_cost"].map(fmt_usd), "Missing days": rbm["missing_day_count"].fillna(0).astype(int)})
    _draw_table(fig, 0.69, 0.88, 0.27, t, row_h=0.0355, font=7, first_col_width=0.25)
    pdf.save(fig)


def page_text(pdf: Pdf, title: str, items: list[tuple[str, str]]) -> None:
    """Paginate (heading, paragraph) items over as many pages as needed."""
    fig, y = pdf.page(title), 0.88
    for head, body in items:
        lines = _wrap_lines(body, 155)
        need = 0.022 * (len(lines) + 1) + 0.01
        if y - need < 0.06:
            pdf.save(fig)
            fig, y = pdf.page(f"{title} (continued)"), 0.88
        if head:
            fig.text(0.04, y, head, fontsize=9, weight="bold", color=TEXT, va="top")
            y -= 0.022
        for ln in lines:
            fig.text(0.04, y, ln, fontsize=8.5, color=TEXT_2, va="top")
            y -= 0.02
        y -= 0.012
    pdf.save(fig)


def write_pdf(inp: ReportInputs, path: Path, h: dict[str, Any]) -> int:
    """Write the PDF readout and return the page count."""
    months = _window_months(inp)
    partial = set(h["partial_months"])
    with plt.rc_context({"text.parse_math": False, "font.family": "DejaVu Sans", "pdf.fonttype": 42}):
        return _write_pages(path, inp, h, months, partial)


def _draw(pdf: Pdf, name: str, fn: Callable[..., None], *args: Any) -> None:
    """Draw one page. If it fails, log the error, add a page that says so, and carry on with the rest."""
    try:
        fn(pdf, *args)
    except Exception as exc:  # noqa: BLE001 - one bad page must not cost the client the whole readout
        log.exception("PDF page '%s' could not be drawn", name)
        plt.close("all")
        pdf.failed.append(name)
        fig = pdf.page(f"{name}: page could not be drawn",
                       "The rest of the readout is complete. The tables behind this page are in the workbook.")
        fig.text(0.04, 0.84, "\n".join(_wrap_lines(f"{type(exc).__name__}: {exc}", 150)[:6]), fontsize=9,
                 color=TEXT, va="top")
        pdf.save(fig)


def _write_pages(path: Path, inp: ReportInputs, h: dict[str, Any], months: list[str], partial: set[str]) -> int:
    pdf = Pdf(path, inp)
    method = [("Standard usage interpretation", P85_INTERPRETATION)]
    method += [("This run" if i == 0 else "", s) for i, s in enumerate(method_sentences(inp.forecast))]
    pages: list[tuple[str, Callable[..., None], tuple[Any, ...]]] = [
        ("Summary", page_summary, (h,)),
        ("Month-over-month net spend by product", page_product_mom, (months, partial)),
        ("Monthly net spend and forecast", page_org_forecast, ()),
        ("Forecast by Director", page_director_forecast, ()),
        ("What drove the change in net spend", page_spend_drivers, (h, months)),
        ("Spend drivers by Director", page_director_drivers, ()),
        ("Net cost per active user", page_user_cost, (months,)),
        ("Included credit (quota) utilization", page_quota, (months, partial)),
        ("Model substitution savings", page_substitution, (h,)),
        *[(f"Net spend by {title}", page_category, (title, key, sheet, months, partial))
          for title, key, sheet in CATEGORIES],
        ("Tokenomics", page_tokens, (months, partial)),
        ("Spend concentration", page_concentration, (months, partial)),
        ("Data quality", page_quality, ()),
        ("Forecast method", page_text, ("Forecast method", method)),
        ("Assumptions", page_text, ("Assumptions", [(f"{i}. {t}" + (f"  [{k}]" if k else ""), a)
                                                    for i, (t, a, k) in enumerate(ASSUMPTIONS, start=1)])),
    ]
    try:
        for name, fn, args in pages:
            _draw(pdf, name, fn, *args)
    finally:
        pdf.close()
    if pdf.failed:
        log.error("%d PDF page(s) could not be drawn and were replaced with an error page: %s",
                  len(pdf.failed), ", ".join(pdf.failed))
    log.info("Wrote %d PDF pages to %s", pdf.n, path)
    return pdf.n


# ============================================================================
# finops/report.py
# Write the two report outputs: the Excel workbook and the PDF readout.
# ============================================================================

import logging
import os
from pathlib import Path


log = logging.getLogger(__name__)

XLSX_NAME = "copilot_finops_report.xlsx"
PDF_NAME = "copilot_finops_report.pdf"


def write_report(inp: ReportInputs, out_dir: Path) -> dict[str, Path]:
    """Write copilot_finops_report.xlsx and copilot_finops_report.pdf to out_dir.

    Both files are written under temporary names and renamed only when both
    are finished, so a failed run never leaves a partial report behind.
    """
    out_dir.mkdir(parents=True, exist_ok=True)
    h = headline(inp)
    paths = {"xlsx": out_dir / XLSX_NAME, "pdf": out_dir / PDF_NAME}
    tmp = {k: p.with_name(f".tmp-{p.name}") for k, p in paths.items()}
    try:
        write_excel(inp, tmp["xlsx"], h)
        write_pdf(inp, tmp["pdf"], h)
        for k in paths:
            os.replace(tmp[k], paths[k])
    finally:
        for t in tmp.values():
            t.unlink(missing_ok=True)
    log.info("Wrote report to %s", out_dir)
    return paths


# ============================================================================
# finops/pipeline.py
# End-to-end pipeline: load, normalize, showback, tokenomics, unit economics, forecast, report.
# ============================================================================

import logging
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

import pandas as pd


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


# ============================================================================
# CLI
# ============================================================================

INPUT_DATA_NAME = "input_data.csv"


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    """Parse command-line arguments."""
    p = argparse.ArgumentParser(description="GitHub Copilot FinOps and tokenomics report")
    p.add_argument("--source", choices=["csv", "api"], default="csv",
                   help="csv: read --input (default). api: pull enterprise usage exports from the GitHub REST API")
    p.add_argument("--input", help="CSV export of the Copilot AI usage report (required for --source csv)")
    p.add_argument("--enterprise", help="Enterprise slug for --source api (default api.enterprise in config)")
    p.add_argument("--start", help="First usage date for --source api, YYYY-MM-DD (default data_start_date)")
    p.add_argument("--end", help="Last usage date for --source api, YYYY-MM-DD (default the as-of date)")
    p.add_argument("--refresh", action="store_true", help="--source api: request new exports instead of the cache")
    p.add_argument("--ca-bundle", help="--source api: PEM file with your company's root certificate, for networks "
                   "that re-sign HTTPS (CERTIFICATE_VERIFY_FAILED)")
    p.add_argument("--mapping", help="Optional mapping.csv (username or cost_center_name to org fields)")
    p.add_argument("--config", help="Optional config.yaml; defaults are used for missing keys")
    p.add_argument("--as-of", help="As-of date YYYY-MM-DD (default today); decides which months are complete")
    p.add_argument("--output-dir", help="Base output directory (default from config, 'output')")
    p.add_argument("--log-level", default="INFO", choices=["DEBUG", "INFO", "WARNING", "ERROR"])
    return p.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    """CLI entry point."""
    args = parse_args(argv)
    logging.basicConfig(level=args.log_level, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    logging.getLogger("matplotlib").setLevel(logging.WARNING)
    log = logging.getLogger("copilot_finops")
    try:
        cfg = load_config(args.config)
        as_of = date.fromisoformat(args.as_of) if args.as_of else date.today()
        base = Path(args.output_dir or cfg["output_dir"])
        out_dir = base / date.today().isoformat()
        if args.source == "api":
            start = date.fromisoformat(args.start).isoformat() if args.start else str(cfg["data_start_date"])
            end = date.fromisoformat(args.end).isoformat() if args.end else as_of.isoformat()
            if args.ca_bundle:
                cfg["api"]["ca_bundle"] = args.ca_bundle
            pull = fetch_usage(cfg, args.enterprise, start, end, refresh=args.refresh, token=GITHUB_TOKEN or None)
            out_dir.mkdir(parents=True, exist_ok=True)
            input_csv = out_dir / INPUT_DATA_NAME
            pull.frame.to_csv(input_csv, index=False)
            log.info("Wrote %d combined API rows to %s", len(pull.frame), input_csv)
            source = ApiExportSource(input_csv, pull.label)
            result = run_pipeline(source, cfg, as_of, out_dir, args.mapping, source_quality=pull.quality)
        else:
            if not args.input:
                raise ValueError("--input is required with --source csv")
            result = run_pipeline(CsvSource(args.input), cfg, as_of, out_dir, args.mapping)
    except (FileNotFoundError, ValueError, GitHubApiError) as exc:
        log.error("%s", exc)
        return 2
    log.info("Report written to %s", result.paths["xlsx"].parent)
    for name, path in result.paths.items():
        log.info("  %s: %s", name, path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
