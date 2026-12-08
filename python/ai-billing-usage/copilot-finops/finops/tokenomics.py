"""Token economics by model and month, plus spend concentration."""

from __future__ import annotations

import math
from typing import Any

import pandas as pd

from .normalize import TOKEN_COLUMNS, safe_div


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
