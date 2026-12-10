"""Write the Excel workbook."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pandas as pd
from openpyxl.styles import Font
from openpyxl.utils import get_column_letter

from .assumptions import P85_INTERPRETATION, assumptions_table
from .readout import ReportInputs, method_sentences, summary_table
from .unit_economics import DRIVER_METHOD

# Loader tables added below the existing Data_Quality tables, in this order.
SOURCE_TABLES: list[tuple[str, str]] = [
    ("dq_source", "Data source"),
    ("dq_source_exports", "API exports used (one per report type and month)"),
    ("dq_rows_by_source", "Rows by source"),
    ("dq_blank_username_by_month", "Rows with blank username by month"),
    ("dq_ai_reconciliation", "AI consumption net_amount by month: detailed vs ai_credit export"),
    ("dq_source_columns_added_blank", "Input columns missing from the source export (added blank)"),
    ("dq_source_unmapped_columns", "Source columns not mapped to any input column (not used)"),
    ("dq_source_date_parse_failures", "Source date values that could not be parsed"),
]
CURRENCY_FMT = '"$"#,##0.00'
INT_FMT = "#,##0"
PCT_FMT = "0.0%"
RATIO_FMT = "0.00"
RATE_FMT = '"$"#,##0.0000'


def _number_format(col: str) -> str | None:
    c = col.lower()
    if c in ("month", "period") or "rank" in c:
        return None
    if c.endswith("_pct") or c.endswith("_share") or c.startswith("share") or c in (
        "rate_efficiency", "cache_hit_ratio", "top_users_share", "top_repos_share", "spike_ratio",
        "share_of_baseline", "share_of_net_cost",
    ):
        return PCT_FMT
    if c in ("output_to_input_ratio", "p90_to_median_ratio") or "credits_per_1k_tokens" in c:
        return RATIO_FMT
    if "cost_per_credit" in c:
        return RATE_FMT
    if any(k in c for k in ("cost", "usd", "amount", "band", "forecast", "baseline", "spike", "overage_exposure",
                             "actual", "diff", "per_1m", "per_active")):
        return CURRENCY_FMT
    if any(k in c for k in ("credits", "tokens", "input", "output", "cache", "rows", "users", "count", "days")):
        return INT_FMT
    return None


def _write_tables(writer: pd.ExcelWriter, sheet: str, tables: list[tuple[str, pd.DataFrame]], notes: list[str] | None = None) -> None:
    """Write titled tables stacked vertically on one sheet and format them."""
    row = 0
    title_rows: list[int] = []
    header_rows: list[tuple[int, list[str]]] = []
    pd.DataFrame().to_excel(writer, sheet_name=sheet, index=False)
    ws = writer.sheets[sheet]
    for note in notes or []:
        ws.cell(row=row + 1, column=1, value=note).font = Font(italic=True, color="666666")
        row += 1
    if notes:
        row += 1
    for title, df in tables:
        ws.cell(row=row + 1, column=1, value=title)
        title_rows.append(row + 1)
        out = df if len(df.columns) else pd.DataFrame({"note": ["No rows"]})
        if out.empty:
            out = pd.DataFrame([{c: None for c in out.columns}])
        out.to_excel(writer, sheet_name=sheet, startrow=row + 1, index=False)
        header_rows.append((row + 2, list(out.columns)))
        for j, col in enumerate(out.columns, start=1):
            fmt = _number_format(str(col))
            if fmt:
                for r in range(row + 3, row + 3 + len(out)):
                    ws.cell(row=r, column=j).number_format = fmt
        row += len(out) + 4
    for r in title_rows:
        ws.cell(row=r, column=1).font = Font(bold=True, size=12)
    for r, cols in header_rows:
        for j in range(1, len(cols) + 1):
            ws.cell(row=r, column=j).font = Font(bold=True)
    widths: dict[int, int] = {}
    for r in ws.iter_rows():
        for c in r:
            if c.value is not None and c.row not in title_rows and not (notes and c.row <= len(notes)):
                widths[c.column] = max(widths.get(c.column, 0), min(len(str(c.value)), 60))
    for j, w in widths.items():
        ws.column_dimensions[get_column_letter(j)].width = max(10, w + 2)
    if len(tables) == 1:
        ws.freeze_panes = ws.cell(row=header_rows[0][0] + 1, column=1)


def write_excel(inp: ReportInputs, path: Path, h: dict[str, Any]) -> None:
    """Write copilot_finops_report.xlsx with all required sheets."""
    sb, tk, dq, fr = inp.showback, inp.tokenomics, inp.quality, inp.forecast
    usage_note = ["Active billable users is a usage count: distinct users with usage rows in the month. It is not an adoption metric."]
    forecast_params = pd.DataFrame([(k, str(v)) for k, v in fr.params.items()], columns=["parameter", "value"])
    with pd.ExcelWriter(path, engine="openpyxl") as writer:
        _write_tables(writer, "Summary", [
            ("Headline", summary_table(inp, h)),
            ("Forecast (standard usage baseline with bands)", fr.org),
            ("Top 5 Directors by net spend", h["top5_directors"]),
            ("Organization total by month", sb["org_monthly"]),
        ], notes=[P85_INTERPRETATION] + usage_note)
        ue = inp.unit_economics
        driver_notes = [DRIVER_METHOD, "Pairs of consecutive complete months only.", h["driver_sentence"]]
        _write_tables(writer, "Spend_Drivers", [
            ("Organization: change in net spend by driver", ue["drivers_org"]),
            ("By Director: change in net spend by driver", ue["drivers_director"]),
        ], notes=driver_notes)
        _write_tables(writer, "Showback_Director", [("Showback by Director", sb["showback_director"])], usage_note)
        _write_tables(writer, "Showback_Department", [("Showback by Department", sb["showback_department"])], usage_note)
        _write_tables(writer, "Showback_CostCenter", [("Showback by Cost_Center_Clean", sb["showback_cost_center"])], usage_note)
        _write_tables(writer, "Users", [(f"Top {inp.cfg['showback']['top_n_users']} users by window net cost", sb["users_top_n"])], usage_note)
        _write_tables(writer, "Models", [
            ("By model", sb["by_model"]), ("By SKU", sb["by_sku"]), ("By product", sb["by_product"]),
        ], usage_note)
        _write_tables(writer, "Repos_Clients", [
            ("By repository", sb["by_repository"]), ("By app_client_id (workload)", sb["by_app_client"]),
        ], usage_note)
        _write_tables(writer, "Tokenomics", [
            ("Tokenomics by model and month", tk["tokenomics_model_month"]),
            ("Tokenomics by model (whole window)", tk["tokenomics_model_window"]),
            ("Spend concentration", tk["concentration"]),
            ("Top repositories (whole window)", tk["top_repositories"]),
        ])
        sub_note = (
            "Target models come from unit_economics.substitutions in config."
            if ue["substitution_mode"] == "configured" else
            "Illustrative upper bound: no unit_economics.substitutions are configured, so every model is compared "
            "with the cheapest model in the data by net cost per 1M tokens. That assumes the cheaper model can do "
            "the same work."
        )
        _write_tables(writer, "Unit_Economics", [
            ("Net cost per active user: distribution by month", ue["user_cost_org"]),
            ("Net cost per active user: distribution by Director and month", ue["user_cost_director"]),
            ("Included credit (quota) utilization by month", ue["quota_org"]),
            ("Included credit (quota) utilization by Director and month", ue["quota_director"]),
            ("Model substitution savings: latest complete month by shift share", ue["substitution_summary"]),
            ("Model substitution savings by month and model", ue["substitution"]),
        ], notes=[
            "Cost per user percentiles use each active user's net cost in the month. Partial months are flagged "
            "with complete_month = False and run low.",
            "Quota utilization = AI credits used / total_monthly_quota per user-month. A user-month counts under "
            "the Director with the most net spend that month. Unused included credits are valued at the average "
            "net cost per credit; that value is an indicator of unused capacity, not a refund.",
            sub_note,
        ])
        _write_tables(writer, "Forecast", [
            ("Method", pd.DataFrame({"description": method_sentences(fr)})),
            ("Parameters", forecast_params),
            ("Org forecast", fr.org),
            ("History: actual, standard baseline and spike by month", fr.history),
            ("Director forecast (bands allocated from org)", fr.director),
            ("Reconciliation: Director totals vs org total", fr.reconciliation),
        ], notes=[P85_INTERPRETATION])
        _write_tables(writer, "Data_Quality", [
            ("Checks", dq["dq_checks"]),
            ("Row counts by month", dq["dq_rows_by_month"]),
            ("Excluded rows", dq["dq_excluded_rows"]),
            ("Months with missing days", dq["dq_missing_days"]),
            ("Duplicate groups (top 50)", dq["dq_duplicate_groups"]),
            ("Director mapping source", dq["dq_director_mapping_source"]),
            ("Unmapped users", dq["dq_unmapped_users"]),
            ("Unmapped cost centers", dq["dq_unmapped_cost_centers"]),
            *[(title, dq[key]) for key, title in SOURCE_TABLES if key in dq],
        ])
        _write_tables(writer, "Assumptions", [("Assumptions", assumptions_table(inp.cfg))])
