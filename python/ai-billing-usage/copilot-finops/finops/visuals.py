"""Write the PDF readout: summary, forecast, unit economics, and monthly visuals for every category.

Each category page shows net cost by month as stacked bars (largest members
plus Other) with the same numbers in a table underneath. Rate measures
(cost per 1M tokens, cache hit ratio, concentration shares) are lines, since
they do not add up across members.
"""

from __future__ import annotations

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

from .assumptions import ASSUMPTIONS, P85_INTERPRETATION  # noqa: E402
from .normalize import safe_div  # noqa: E402
from .readout import ReportInputs, fmt_pct, fmt_usd, method_sentences, model_sentence  # noqa: E402
from .unit_economics import (  # noqa: E402
    DRIVER_COLS, DRIVER_LABELS, DRIVER_METHOD, NO_QUOTA_COL, QUOTA_BANDS, USERS_COL,
)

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
