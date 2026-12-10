"""Data quality checks reported on the Data_Quality sheet."""

from __future__ import annotations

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
