"""Normalization tests: headers, date guard, mapping, metrics, data quality."""

from __future__ import annotations

import logging

import pandas as pd
import pytest

from conftest import daily_rows, make_row
from finops.normalize import normalize_headers


def test_header_normalization():
    cols = ["date", "*Rate Efficiency", "*Overage Exposure", "Cost_Center_Clean", "Month", "netAmount"]
    assert normalize_headers(cols) == [
        "date", "rate_efficiency", "overage_exposure", "cost_center_clean", "month", "net_amount",
    ]


def test_date_guard_excludes_pre_start_rows(run):
    rows = daily_rows("2026-05", 4, 10.0) + daily_rows("2026-06", 5, 10.0)
    res = run(rows, as_of="2026-07-01")
    assert res.normalized.stats["pre_start_rows"] == 4
    assert res.normalized.df["date"].min() == pd.Timestamp("2026-06-01")
    assert len(res.normalized.df) == 5
    checks = res.quality["dq_checks"].set_index("check")["value"]
    assert checks["Rows excluded by date guard (before data_start_date)"] == 4
    excl = res.quality["dq_excluded_rows"].set_index("exclusion_reason")["rows"]
    assert excl["before data start date"] == 4


def test_date_guard_is_configurable(run):
    rows = daily_rows("2026-05", 4, 10.0) + daily_rows("2026-06", 5, 10.0)
    res = run(rows, as_of="2026-07-01", overrides={"data_start_date": "2026-05-01"})
    assert res.normalized.stats["pre_start_rows"] == 0
    assert len(res.normalized.df) == 9


def test_date_guard_logs_warning(run, caplog):
    with caplog.at_level(logging.WARNING):
        run(daily_rows("2026-05", 2, 1.0) + daily_rows("2026-06", 2, 1.0), as_of="2026-07-01")
    assert any("date guard" in r.message for r in caplog.records)


def test_rows_after_as_of_are_excluded(run):
    res = run(daily_rows("2026-06", 10, 1.0), as_of="2026-06-05")
    assert res.normalized.stats["after_as_of_rows"] == 5
    assert len(res.normalized.df) == 5


def test_month_recomputed_and_input_metrics_ignored(run):
    res = run([make_row("2026-06-15", 5.0, gross=10.0)], as_of="2026-07-01")
    df = res.normalized.df
    assert df.loc[0, "month"] == "2026-06"
    assert df.loc[0, "rate_efficiency"] == pytest.approx(0.5)
    assert df.loc[0, "overage_exposure"] == 0  # quota is large, input value 999 ignored


def test_rate_efficiency_null_when_gross_zero(run):
    res = run([make_row("2026-06-15", 0.0, gross=0.0)], as_of="2026-07-01")
    assert pd.isna(res.normalized.df.loc[0, "rate_efficiency"])


def test_missing_tokens_become_zero(run):
    res = run([make_row("2026-06-15", 1.0, input="", cache_read="")], as_of="2026-07-01")
    assert res.normalized.df.loc[0, "input"] == 0
    assert res.normalized.df.loc[0, "cache_read"] == 0


def test_aic_nonzero_warns(run, caplog):
    with caplog.at_level(logging.WARNING):
        res = run([make_row("2026-06-15", 1.0, aic_quantity=3)], as_of="2026-07-01")
    assert res.normalized.stats["aic_nonzero_rows"] == 1
    assert any("aic_quantity" in r.message for r in caplog.records)


def test_overage_chronological_prorates_crossing_row(run):
    # Quota 100 credits. Rows of 60, 60, 60 credits at $1 net per credit-row.
    rows = [make_row(f"2026-06-0{i}", 6.0, quantity=60, total_monthly_quota=100) for i in (1, 2, 3)]
    res = run(rows, as_of="2026-07-01")
    df = res.normalized.df.sort_values("date")
    assert df["overage_credits"].tolist() == pytest.approx([0, 20, 60])
    assert df["overage_exposure"].tolist() == pytest.approx([0, 2.0, 6.0])
    director = res.showback["showback_director"]
    assert director["overage_exposure"].sum() == pytest.approx(8.0)


def test_mapping_precedence_and_unallocated(run, tmp_path):
    mapping = tmp_path / "mapping.csv"
    pd.DataFrame([
        {"username": "alice", "cost_center_name": "", "department": "UserDept", "cost_center_clean": "UserCC", "director": "UserDir"},
        {"username": "", "cost_center_name": "CC-2", "department": "CCDept", "cost_center_clean": "CC2", "director": "CCDir"},
    ]).to_csv(mapping, index=False)
    rows = [
        make_row("2026-06-01", 1.0, username="alice", cost_center_name="CC-2"),
        make_row("2026-06-01", 2.0, username="bob", cost_center_name="CC-2"),
        make_row("2026-06-01", 3.0, username="carol", cost_center_name="CC-3"),
        make_row("2026-06-01", 4.0, username="dave", cost_center_name="CC-4", Director="", Department="", Cost_Center_Clean=""),
    ]
    res = run(rows, as_of="2026-07-01", mapping=mapping)
    d = res.normalized.df.set_index("username")
    assert d.loc["alice", "director"] == "UserDir"
    assert d.loc["bob", "director"] == "CCDir"
    assert d.loc["carol", "director"] == "Dana"  # input fallback
    assert d.loc["dave", "director"] == "Unallocated"
    assert d.loc["dave", "mapping_source"] == "unallocated"
    unmapped = res.quality["dq_unmapped_users"]
    assert list(unmapped["username"]) == ["dave"]


def test_quality_checks(run):
    rows = [
        make_row("2026-06-01", 1.0),
        make_row("2026-06-01", 1.0),  # duplicate key
        make_row("2026-06-03", 5.0, gross=4.0, model="other"),  # net > gross, 2026-06-02 missing
        make_row("2026-06-04", -1.0, model="neg"),
    ]
    res = run(rows, as_of="2026-07-01")
    checks = res.quality["dq_checks"].set_index("check")["value"]
    assert checks["Duplicate rows (in duplicate groups)"] == 2
    assert checks["Duplicate rows (extra beyond first)"] == 1
    assert checks["Rows where net_amount > gross_amount"] == 1
    assert checks["Negative net_amount"] == 1
    md = res.quality["dq_missing_days"].set_index("month")
    assert "2026-06-02" in md.loc["2026-06", "missing_dates"]
    # Partial last month is checked only up to the latest date present.
    assert md.loc["2026-06", "expected_days"] == 4


def test_mom_change(run):
    rows = daily_rows("2026-06", 2, 10.0) + daily_rows("2026-07", 2, 15.0)
    res = run(rows, as_of="2026-08-01")
    org = res.showback["org_monthly"].set_index("month")
    assert pd.isna(org.loc["2026-06", "mom_change_usd"])
    assert org.loc["2026-07", "mom_change_usd"] == pytest.approx(10.0)
    assert org.loc["2026-07", "mom_change_pct"] == pytest.approx(0.5)


def test_concentration(run):
    rows = []
    for i in range(10):
        rows.append(make_row("2026-06-01", float(i + 1), username=f"u{i}", user_id=str(i)))
    res = run(rows, as_of="2026-07-01")
    c = res.tokenomics["concentration"].set_index("period")
    assert c.loc["All", "top_user_count"] == 1
    assert c.loc["All", "top_users_share"] == pytest.approx(10 / 55)
