"""Single list of report assumptions used by the Assumptions sheet and the PDF.

The same list is written out in the copilot_finops.py module docstring and in
README.md. tests/test_report.py checks that the three copies stay in step.
"""

from __future__ import annotations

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
