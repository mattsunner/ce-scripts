"""Unit economics: spend drivers, cost per user distribution, quota use and model substitution savings.

Spend drivers split each month's change in net spend into four parts with a
sequential substitution that adds up exactly to the change:

    spend = users x tokens per user x credits per token x cost per credit

    users effect         = spend at the new user count, old everything else, minus old spend
    usage volume effect  = then also the new tokens per user
    model mix effect     = then also the new credits per token (pricier models use more credits per token)
    rate effect          = then also the new cost per credit (discounts and price changes)

When a group has no users in the prior month the whole change is the users
effect. When tokens are missing in either month the model mix effect is folded
into usage volume. When credits are missing in the prior month the rate effect
is folded into model mix.
"""

from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd

from .normalize import safe_div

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
