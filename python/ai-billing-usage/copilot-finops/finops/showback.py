"""Monthly showback tables by organizational, user, model and workload groupings."""

from __future__ import annotations

from typing import Any

import pandas as pd

from .normalize import safe_div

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
