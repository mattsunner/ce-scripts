# Copilot FinOps and Tokenomics Report

A Python CLI that turns the GitHub Copilot AI usage report into a usage-based
showback model, token economics, data quality checks, and a 3-month spend
forecast built on standard (P85) usage.

Scope of this first pass is **usage cost only**. Seat licenses, idle seats, and
adoption against assigned seats are out of scope.

## Setup

Requires Python 3.11 or later.

```bash
cd python/ai-billing-usage/copilot-finops
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

Using uv instead:

```bash
uv venv .venv && uv pip install --python .venv/bin/python -r requirements.txt
```

## Usage

```bash
python copilot_finops.py --input usage.csv [--mapping mapping.csv] [--config config.yaml] [--as-of YYYY-MM-DD]
```

| Argument | Required | Description |
|---|---|---|
| `--source` | no | `csv` (default) reads `--input`. `api` pulls the exports from the GitHub REST API |
| `--input` | with `--source csv` | CSV export of the GitHub Copilot AI usage report |
| `--enterprise` | with `--source api` | Enterprise slug. Default `api.enterprise` in config |
| `--start`, `--end` | no | API date window. Default `data_start_date` to the as-of date |
| `--refresh` | no | API only: request new exports instead of using the cache |
| `--mapping` | no | Organizational mapping file (see below) |
| `--config` | no | YAML config. Missing keys use the defaults in `finops/config.py` |
| `--as-of` | no | Decides which months are complete. Default is today |
| `--output-dir` | no | Base output folder. Default `output` |
| `--log-level` | no | DEBUG, INFO, WARNING or ERROR. Default INFO |

Try it on synthetic data:

```bash
python -m finops.synthetic --out sample/usage_sample.csv
python copilot_finops.py --input sample/usage_sample.csv --config config.yaml --as-of 2026-12-08
```

Run the tests:

```bash
python -m pytest
```

### Pulling usage from the GitHub REST API

```bash
export GITHUB_TOKEN=...   # classic PAT of an enterprise owner or billing manager
python copilot_finops.py --source api --enterprise my-enterprise --mapping mapping.csv
```

The API source uses the enterprise usage report exports
(`/enterprises/{enterprise}/settings/billing/reports`). It does not use the
organization billing usage endpoints, which are summarized and have no username.

1. GitHub rejects `detailed` exports longer than 31 days, so the window is split
   into calendar months (`api.max_days_per_export`). For each report type in
   `api.report_types` (default `detailed` and `ai_credit`) and each month it
   reuses the cached download, else a completed export with the same window
   or still in progress in the export list (exports are kept 31 days), else
   requests a new one. GitHub allows one export in progress per enterprise, so
   exports run one after another; if someone else's export is running, the
   script waits for it. Each month is cached when it downloads, so rerunning
   after an error resumes where it stopped. `--refresh` always requests new
   exports.
2. It polls each export (10s backoff doubling to 60s, `api.poll_timeout_s`,
   default 30 minutes per export), retries 429 and 5xx up to 3 times honoring Retry-After,
   and downloads every file. Plain CSV, gzip and zip are detected by content.
3. Each export is mapped onto the input columns: headers are snake_cased, then
   `api.aliases` maps known GitHub header variants (add entries there when
   GitHub renames a column). Unmapped columns are logged and listed on the
   Data_Quality sheet; missing columns are added blank. Dates in ISO, ISO with
   time zone, or M/D/YYYY become YYYY-MM-DD in UTC.
4. AI consumption rows (SKU containing `ai_credit` or `premium_request`, so both
   `copilot_ai_credit` and `Copilot AI Credits`) come from the `ai_credit`
   export only; every other row comes from `detailed`. Nothing is counted twice.
5. The combined rows are written to `input_data.csv` next to the report and the
   report runs on that file exactly as it would on a CSV export.

Raw downloads are cached in `cache/<report_type>_<start>_<end>/` (one folder per month; `api.cache_dir`,
git-ignored). A cached run needs no token. The token is read from `GITHUB_TOKEN`
only, is sent only to the API host (never to download storage hosts), and is
never logged or written to disk. GHE.com: set `api.base_url` to
`https://api.SUBDOMAIN.ghe.com`.

On a corporate network that inspects HTTPS (for example Zscaler), Python may
fail with `CERTIFICATE_VERIFY_FAILED` because the company root certificate is
not in its trust store. Either install `truststore` (`python -m pip install
truststore`), which makes Python use the Windows or macOS certificate store, or
pass the company root certificate as a PEM file with `--ca-bundle root.pem`
(or `api.ca_bundle` in config, or `SSL_CERT_FILE`). Verification is never
turned off.

Note that the `detailed` export covers every metered SKU (Copilot seats, GHAS,
Actions, Codespaces), so API runs report on more than Copilot AI usage.

### Single-file version for client machines

`dist/copilot_finops_standalone.py` is the whole tool in one file. Copy it to
the client machine on its own; config.yaml is optional because the defaults
are built in. It takes the same arguments as `copilot_finops.py`.

```bash
python -m pip install pandas numpy matplotlib openpyxl pyyaml   # pyyaml only needed for --config
python copilot_finops_standalone.py --input usage.csv --as-of 2026-12-08
```

If a package is missing, the script prints the install command and exits with code 3.

The file is generated. Do not edit it by hand. Change `copilot_finops.py` or
`finops/`, then rebuild:

```bash
python build_standalone.py          # rewrite dist/copilot_finops_standalone.py
python build_standalone.py --check  # exit 1 if it is out of date
```

`tests/test_standalone.py` fails if the file is out of date, and checks that it
produces the same tables as the package when run alone in an empty folder.

### Outputs

Two files are written to `./output/<run_date>/`, where run_date is the date the tool runs. API runs also write `input_data.csv`, the combined rows the report was built from:

| File | Contents |
|---|---|
| `copilot_finops_report.xlsx` | Every table. Sheets: Summary, Spend_Drivers, Showback_Director, Showback_Department, Showback_CostCenter, Users, Models, Repos_Clients, Tokenomics, Unit_Economics, Forecast, Data_Quality, Assumptions |
| `copilot_finops_report.pdf` | Readout and visuals, landscape letter. See the page list below |

PDF pages:

1. Summary: total spend, month-over-month change, most used model (month to date and latest complete month, by AI credits), unit economics headlines, 3-month forecast with bands, top 5 Directors, unallocated spend (window and latest complete month), and the standard usage interpretation.
2. Month-over-month net spend by product: stacked bars by product with each month's total and change from the prior month above the bar (the partial month is lighter and labelled MTD), and a table with the MoM change in dollars and percent.
3. Monthly net spend with the standard baseline, forecast and bands, plus the monthly figures.
4. Forecast by Director (stacked baseline with the org band) and its table.
5. What drove the change in net spend: a waterfall for the latest complete month (active users, usage volume per user, model mix, rate per credit) and the split for every month.
6. Spend drivers by Director for the latest complete month.
7. Net cost per active user: median, P75, P90 and mean by month.
8. Included credit (quota) utilization: users by share of quota used, unused included credits and their value, credits over quota.
9. Model substitution savings: monthly savings by model at each shift share, with the annualized total.
10. One page per category with net spend by month as stacked bars and the same figures in a table: Director, Department, Cost center, User, Model, SKU, Repository, Workload (app_client_id). Product is on page 2.
11. Tokenomics: cost per 1M tokens by model, token volume by type, and cache hit ratio by model, all by month.
12. Spend concentration by month (top users share, top repositories share).
13. Data quality checks and rows by month.
14. Forecast method for this run, and the assumptions.

The Data_Quality sheet ends with the data source tables: the source used (api
or csv), report types, export ids and created_at; rows per source; rows with a
blank username by month; for API runs, monthly AI net_amount in the detailed vs
ai_credit export with the difference (months over `api.reconcile_tolerance_usd`,
default $1, are flagged and logged as warnings), input columns the exports
lacked, unmapped export columns, and date values that could not be parsed.

Partial months are labeled on every chart and shown lighter in stacked bars.
The PDF covers the most recent 12 months (`pdf.max_months`); the workbook has everything.

### Mapping file

`mapping.csv` is optional. Headers are normalized the same way as the input.

| Column | Description |
|---|---|
| `username` | Filled in: user-level rule. Wins over a cost-center rule |
| `cost_center_name` | Used when `username` is blank: cost-center rule |
| `department` | Department to assign |
| `cost_center_clean` | Clean cost center to assign |
| `director` | Director to assign |

Each field is resolved separately in this order: user rule, cost-center rule,
input column, then `Unallocated`.

## Code layout

| Path | Purpose |
|---|---|
| `copilot_finops.py` | CLI entry point. Its docstring holds the assumptions |
| `finops/loaders.py` | `DataSource` interface, `CsvSource`, mapping loader |
| `finops/github_usage.py` | GitHub REST API source: export client, polling, downloads, cache, header aliases, AI SKU split, reconciliation |
| `finops/normalize.py` | Headers, typing, date guard, org mapping, rate efficiency, overage exposure |
| `finops/showback.py` | Monthly showback tables |
| `finops/tokenomics.py` | Token economics by model and spend concentration |
| `finops/unit_economics.py` | Spend drivers, cost per user distribution, quota utilization, model substitution savings |
| `finops/forecast.py` | P85 baseline forecast, bands, Director reconciliation |
| `finops/quality.py` | Data_Quality checks |
| `finops/readout.py` | Headline figures and plain-language text shared by both outputs |
| `finops/workbook.py` | Excel workbook |
| `finops/visuals.py` | PDF readout and charts |
| `finops/report.py` | Writes the two output files |
| `finops/assumptions.py` | Assumptions list used by the Assumptions sheet |
| `finops/config.py` | Defaults and YAML loading |
| `finops/synthetic.py` | Synthetic data generator for tests and demos |
| `config.yaml` | Annotated configuration |
| `build_standalone.py` | Builds the single-file version |
| `dist/copilot_finops_standalone.py` | Generated single-file version for client machines |
| `tests/` | pytest suite |

## Input columns

Headers are normalized to snake_case with asterisks stripped, so
`*Rate Efficiency` becomes `rate_efficiency`.

| Column | Type | Use |
|---|---|---|
| `date` | date | Usage date. Drives Month, partial-month logic and the date guard |
| `username` | text | User key for active users, caps and overage |
| `user_id` | text | Part of the duplicate key |
| `product` | text | Showback grouping |
| `sku` | text | Showback grouping, part of the duplicate key |
| `model` | text | Showback and tokenomics grouping, part of the duplicate key |
| `quantity` | number | AI credits |
| `unit_type` | text | Kept, not used |
| `applied_cost_per_quantity` | number | Kept, not used |
| `gross_amount` | number | List-price dollars |
| `discount_amount` | number | Kept, not used |
| `net_amount` | number | Actual dollars. Used for all showback and the forecast |
| `total_monthly_quota` | number | Included AI credits per user per month, used for overage exposure and quota utilization |
| `organization` | text | Kept, not used |
| `app_client_id` | text | Workload grouping (IDE chat, CLI, agent). Readable labels via `app_client_labels` |
| `repository` | text | Showback grouping, concentration, part of the duplicate key |
| `cost_center_name` | text | Mapping key for cost-center rules |
| `aic_quantity`, `aic_gross_amount` | number | Ignored. Warning logged if non-zero |
| `input`, `output`, `image_input`, `image_output`, `cache_read`, `cache_write` | number | Token counts. Missing values become 0 |
| `Month` | text | Ignored and recomputed from `date` |
| `Department`, `Cost_Center_Clean`, `Director` | text | Fallback org mapping when the mapping file has no match |
| `*Rate Efficiency`, `*Overage Exposure` | number | Ignored and recomputed |

## Output columns

| Column | Definition |
|---|---|
| `active_billable_users_usage_count` | Distinct users with usage rows in the month. A usage count, not adoption |
| `credits` | Sum of `quantity` |
| `gross_cost` | Sum of `gross_amount` |
| `net_cost` | Sum of `net_amount` |
| `cost_per_active_billable_user` | `net_cost / active_billable_users_usage_count` |
| `rate_efficiency` | `sum(net_amount) / sum(gross_amount)`, null when gross is 0 |
| `overage_exposure` | Net cost of credits beyond the user's monthly quota |
| `mom_change_usd`, `mom_change_pct` | Change in `net_cost` from the same group in the prior month |
| `complete_month` | False for the partial month |
| `cost_per_1m_tokens` | Net cost per 1M tokens of all types |
| `cost_per_1m_io_tokens` | Net cost per 1M input plus output tokens |
| `cache_hit_ratio` | `cache_read / (input + cache_read)` |
| `output_to_input_ratio` | `output / input` |
| `baseline_forecast`, `lower_band`, `upper_band` | See the forecast method below |
| `change_from_users_usd`, `change_from_usage_volume_usd`, `change_from_model_mix_usd`, `change_from_rate_usd` | Spend drivers: the four parts of `change_usd`, which add up exactly |
| `tokens_per_user`, `credits_per_1k_tokens`, `cost_per_credit` | The factors behind the spend drivers |
| `cost_per_user_p50` ... `cost_per_user_p99`, `p90_to_median_ratio` | Spread of monthly net cost per active user |
| `users_under_25pct_of_quota` ... `users_over_100pct_of_quota` | Users by share of `total_monthly_quota` used |
| `unused_included_credits`, `unused_included_value_usd` | Included credits not used, and their value at the average net cost per credit |
| `savings_at_<n>pct_shift_usd` | Model substitution savings if n% of a model's tokens moved to its target model |

## Standard usage interpretation

Standard usage is each user's daily spend capped at their own 85th percentile. Spend above that cap is treated as spike usage. The baseline forecast is built only from standard usage. Spike usage is shown as an upper band, not added to the baseline.

## Assumptions

Each assumption has its config key where one applies. The same list appears in
the `copilot_finops.py` docstring and on the Assumptions sheet.

| # | Topic | Assumption | Config key |
|---|---|---|---|
| 1 | Data start | Data starts 2026-06-01. Rows dated earlier are excluded by the date guard and counted in Data_Quality. | `data_start_date` |
| 2 | Billing model | All usage is native AI credit billing. quantity is AI credits; gross_amount and net_amount are dollars. aic_quantity and aic_gross_amount are ignored; a warning is logged if any are non-zero. | |
| 3 | Scope | Usage cost only. No seat or license cost is included. | |
| 4 | No adoption or delivery metrics | No adoption or delivery output metrics. Those require the seats API and PR or commit data. Active billable users is a usage count (distinct users with usage rows in the month), not adoption. | |
| 5 | Actual cost | net_amount is actual cost for showback. gross_amount is kept for list-price views. | |
| 6 | Rate efficiency | rate_efficiency = net_amount / gross_amount, the share of list price actually paid. Null when gross_amount is 0. Group values are weighted: sum(net_amount) / sum(gross_amount). | `metrics.rate_efficiency` |
| 7 | Overage exposure | overage_exposure = net cost of usage beyond the included monthly allotment (total_monthly_quota, in AI credits), per user per month. The quota is the max value per user-month. Credits past the quota are found in date order and the crossing row is prorated. Rows with no quota value carry no overage exposure. | `metrics.overage_exposure` |
| 8 | Standard usage (P85) | Standard usage is each user's daily spend capped at their own 85th percentile. Spend above that cap is treated as spike usage. The baseline forecast is built only from standard usage. Spike usage is shown as an upper band, not added to the baseline. | `forecast.percentile` |
| 9 | P85 active days | Each user's percentile is computed over days with usage rows, not over zero-filled calendar days. Users with fewer than min_active_days active days in the lookback are not capped. | `forecast.min_active_days` |
| 10 | Lookback | Caps and the trend fit use the most recent lookback_months complete months. Default is all complete months. | `forecast.lookback_months` |
| 11 | Forecast method | See the method section below. | `forecast.min_months_for_trend`, `forecast.horizon_months`, `forecast.spike_ratio_basis`, `forecast.mape_cap` |
| 12 | Insufficient history | With only one complete month the MAPE is undefined and the lower band equals the baseline forecast. With no complete month no forecast is produced. | |
| 13 | Director forecast | Each Director baseline is forecast with the same method and months as the org, so the baselines add up to the org total. Org bands are allocated to Directors in proportion to baseline so bands reconcile exactly. Independent Director bands are shown for reference. Rounding differences are reported. | |
| 14 | Partial month | A month is complete when its last day is on or before the as-of date (default today). Partial months are shown in showback with complete_month = False, excluded from caps and fitting, and shown as actual to date next to their forecast. Rows dated after the as-of date are excluded. | `--as-of` |
| 15 | Organizational mapping | Department, Cost_Center_Clean and Director come from mapping.csv when given: a username rule wins over a cost_center_name rule. Without a match the input columns are used. Anything still blank is labeled Unallocated and reported on the PDF summary page and the Data_Quality sheet. Unallocated spend on the summary page is net cost where Director is Unallocated. | `--mapping`, `labels.unallocated` |
| 16 | Recomputed columns | Month, Rate Efficiency and Overage Exposure in the input are ignored and recomputed. | |
| 17 | Duplicates | Duplicate rows (date + user_id + model + sku + repository) are reported, not dropped. | |
| 18 | Cost per 1M tokens | Net cost divided by the sum of input, output, cache_read, cache_write, image_input and image_output tokens, times 1,000,000. An input plus output only version is also shown. | `tokenomics.cost_per_million_token_columns` |
| 19 | Spend concentration | Top users are the ceiling of top_user_share times active billable users (minimum 1). Top repositories are the top_repos repositories by net cost. | `concentration.top_user_share`, `concentration.top_repos` |
| 20 | Spend drivers | Net spend = active users x tokens per user x AI credits per token x net cost per credit. Each month's change from the prior complete month is split by changing one factor at a time in that order: active users, usage volume per user, model mix and rate per credit. The four parts add up exactly to the change. With no users in one of the months the whole change is active users; with tokens missing, model mix is folded into usage volume; with prior credits missing, rate is folded into model mix. |  |
| 21 | Cost per user distribution | Percentiles (P50, P75, P90, P99), mean and max of each active user's monthly net cost, by month and by Director. The PDF and the summary use complete months only. |  |
| 22 | Quota utilization | Utilization = AI credits used / total_monthly_quota per user-month, with the quota collapsed as for overage exposure. Bands: under 25%, 25% to 50%, 50% to 100%, over 100%; users with no quota are counted separately. A user-month counts under the Director with the most net spend that month. Unused included credits are valued at the average net cost per credit as an indicator of unused capacity, not a refund. | `metrics.overage_exposure.quota_column` |
| 23 | Model substitution savings | Savings = tokens x (model net cost per 1M tokens - target model net cost per 1M tokens) / 1,000,000 x share moved, for each shift share. Target cost per 1M tokens is taken over all complete months. Targets come from unit_economics.substitutions; when none are configured every model is compared with the cheapest model in the data with non-zero net cost, an illustrative upper bound. The summary uses the latest complete month and annualizes it by 12. | `unit_economics.substitutions`, `unit_economics.shift_shares` |

### Forecast method

1. Build a daily per-user series of net cost.
2. Compute each user's percentile (default 0.85) of daily cost over active days
   in the lookback window (default all complete months). Users with fewer than
   `min_active_days` active days are not capped.
3. Baseline is each user-day capped at the user's cap. Spike is everything above.
4. Sum the baseline by month over complete months only. The partial month is
   excluded from fitting. With at least `min_months_for_trend` (default 3)
   complete months fit a simple linear trend, otherwise use a flat average run rate.
5. Forecast the `horizon_months` (default 3) calendar months after the last
   complete month. The partial month, if any, is the first forecast month and
   its actual to date is shown next to the forecast.
   - `upper_band = baseline_forecast * (1 + mean monthly spike ratio)`, where
     the spike ratio is spike / baseline (`spike_ratio_basis: baseline`).
     Set `spike_ratio_basis: total` to use spike / (baseline + spike) instead.
   - `lower_band = baseline_forecast * (1 - MAPE)`. MAPE comes from refitting on
     all but the last complete month with the same rule and predicting that
     month. It is capped at `mape_cap` (default 1.0) so the band stays at or above 0.
   - Negative trends are floored at 0.
6. Repeat for each Director and reconcile to the org total. The reconciliation
   table on the Forecast sheet shows unrounded and rounded-to-cents differences.
7. The method, parameters, data window, and any fallback used are written in
   plain language to the Forecast sheet and the PDF.

## Future scope

Not built in this pass:

- Seat roster input with license cost allocation and idle seat flags at 30 and 60 days.
- Adoption metrics.
- PR and commit data for cost per merged PR.
