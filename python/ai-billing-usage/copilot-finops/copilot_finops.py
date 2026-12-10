#!/usr/bin/env python3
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

from finops.config import load_config
from finops.github_usage import ApiExportSource, GitHubApiError, fetch_usage
from finops.loaders import CsvSource
from finops.pipeline import run_pipeline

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
