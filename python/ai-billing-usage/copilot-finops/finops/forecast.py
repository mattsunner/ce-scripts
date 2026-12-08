"""Standard-usage (P85) baseline forecast with spike and error bands.

Standard usage is each user's daily spend capped at their own 85th percentile.
Spend above that cap is treated as spike usage. The baseline forecast is built
only from standard usage. Spike usage is shown as an upper band, not added to
the baseline.
"""

from __future__ import annotations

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
