"""Normalize raw Copilot usage rows into a typed, mapped, metric-ready frame."""

from __future__ import annotations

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
