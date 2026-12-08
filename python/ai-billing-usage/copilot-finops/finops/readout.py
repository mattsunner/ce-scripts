"""Shared report inputs, number formatting, headline figures and plain-language text."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np
import pandas as pd

from .forecast import METHOD_FLAT, ForecastResult
from .unit_economics import driver_sentence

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
        **unit_headline(inp),
    }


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
    ]
    return pd.DataFrame(rows, columns=["metric", "value"])
