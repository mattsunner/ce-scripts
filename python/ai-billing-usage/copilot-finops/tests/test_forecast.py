"""Forecast tests: P85 capping, fallback, partial month, Director reconciliation."""

from __future__ import annotations

from datetime import date

import numpy as np
import pandas as pd
import pytest

from conftest import daily_rows, make_row, write_csv
from finops.config import load_config
from finops.forecast import METHOD_FLAT, METHOD_LINEAR, month_is_complete
from finops.loaders import CsvSource
from finops.pipeline import run_pipeline
from finops.synthetic import make_usage


def test_p85_capping(run):
    costs = [float(c) for c in range(1, 21)]  # 20 active days with cost 1..20
    rows = daily_rows("2026-06", 20, costs)
    rows += daily_rows("2026-06", 3, 50.0, username="bob", user_id="2")  # too few days: not capped
    res = run(rows, as_of="2026-07-15")
    fc = res.forecast

    caps = fc.user_caps.set_index("username")
    expected_cap = float(np.quantile(costs, 0.85))
    assert expected_cap == pytest.approx(17.15)
    assert caps.loc["alice", "cap"] == pytest.approx(expected_cap)
    assert bool(caps.loc["alice", "capped"]) is True
    assert caps.loc["alice", "active_days"] == 20
    assert np.isinf(caps.loc["bob", "cap"])
    assert bool(caps.loc["bob", "capped"]) is False

    june = fc.history.set_index("month").loc["2026-06"]
    alice_baseline = sum(min(c, expected_cap) for c in costs)
    alice_spike = sum(costs) - alice_baseline
    assert june["baseline"] == pytest.approx(alice_baseline + 150.0)
    assert june["spike"] == pytest.approx(alice_spike)
    assert june["actual_net_cost"] == pytest.approx(sum(costs) + 150.0)


def test_percentile_is_configurable(run):
    costs = [float(c) for c in range(1, 21)]
    res = run(daily_rows("2026-06", 20, costs), as_of="2026-07-15", overrides={"forecast": {"percentile": 0.5}})
    assert res.forecast.user_caps.iloc[0]["cap"] == pytest.approx(np.quantile(costs, 0.5))


def test_fallback_flat_when_fewer_than_three_months(run):
    rows = daily_rows("2026-06", 10, 10.0) + daily_rows("2026-07", 10, 20.0)
    res = run(rows, as_of="2026-08-10")
    p, org = res.forecast.params, res.forecast.org
    assert p["method"] == METHOD_FLAT
    assert p["fallback_used"] is True
    assert list(org["month"]) == ["2026-08", "2026-09", "2026-10"]
    # Constant daily cost: cap equals the daily value, so baseline equals actual and spike is 0.
    assert org["baseline_forecast"].tolist() == pytest.approx([150.0] * 3)
    assert org["upper_band"].tolist() == pytest.approx([150.0] * 3)
    # Holdout: flat on June (100) predicts July (200): MAPE 0.5.
    assert p["mape_holdout"] == pytest.approx(0.5)
    assert org["lower_band"].tolist() == pytest.approx([75.0] * 3)


def test_single_month_lower_band_equals_baseline(run):
    res = run(daily_rows("2026-06", 10, 10.0), as_of="2026-07-02")
    org = res.forecast.org
    assert res.forecast.params["mape_holdout"] is None
    assert org["lower_band"].tolist() == pytest.approx(org["baseline_forecast"].tolist())
    assert any("insufficient history" in n for n in res.forecast.notes)


def test_linear_trend_with_three_or_more_months(run):
    rows = []
    for i, month in enumerate(["2026-06", "2026-07", "2026-08", "2026-09"], start=1):
        rows += daily_rows(month, 10, 10.0 * i)
    res = run(rows, as_of="2026-10-01")
    p, org = res.forecast.params, res.forecast.org
    assert p["method"] == METHOD_LINEAR
    assert p["fallback_used"] is False
    assert org["baseline_forecast"].tolist() == pytest.approx([500.0, 600.0, 700.0])
    assert p["mape_holdout"] == pytest.approx(0.0, abs=1e-9)


def test_month_is_complete():
    assert month_is_complete("2026-06", date(2026, 6, 30))
    assert not month_is_complete("2026-06", date(2026, 6, 29))


def test_partial_month_excluded_from_fit(run):
    base = []
    for i, month in enumerate(["2026-06", "2026-07", "2026-08"], start=1):
        base += daily_rows(month, 10, 10.0 * i)
    without = run(base, as_of="2026-09-10")
    # Add a partial September with very large spend.
    partial = daily_rows("2026-09", 5, 1000.0)
    with_partial = run(base + partial, as_of="2026-09-10")

    p = with_partial.forecast.params
    assert p["fit_months"] == "2026-06, 2026-07, 2026-08"
    assert p["partial_months_excluded_from_fit"] == "2026-09"
    pd.testing.assert_series_equal(
        with_partial.forecast.org["baseline_forecast"], without.forecast.org["baseline_forecast"]
    )
    assert with_partial.forecast.user_caps.iloc[0]["cap"] == without.forecast.user_caps.iloc[0]["cap"]
    org = with_partial.forecast.org.set_index("month")
    assert org.loc["2026-09", "actual_to_date"] == pytest.approx(5000.0)
    sb = with_partial.showback["org_monthly"].set_index("month")
    assert bool(sb.loc["2026-09", "complete_month"]) is False
    assert bool(sb.loc["2026-08", "complete_month"]) is True


def test_director_totals_reconcile_to_org(tmp_path):
    raw = make_usage(start="2026-06-01", end="2026-11-15", n_users=24, seed=3)
    # One user moves Director mid-window.
    mover = (raw["username"] == "user000") & (raw["date"] >= "2026-09-01")
    raw.loc[mover, "Director"] = "Blake Director"
    path = tmp_path / "usage.csv"
    raw.to_csv(path, index=False)
    res = run_pipeline(CsvSource(path), load_config(), date(2026, 11, 15), None)
    fc = res.forecast

    by_month = fc.director.groupby("month")[["baseline_forecast", "lower_band", "upper_band"]].sum()
    org = fc.org.set_index("month")
    for col in ("baseline_forecast", "lower_band", "upper_band"):
        np.testing.assert_allclose(by_month[col], org[col], rtol=0, atol=1e-6)

    # History is additive too: Director baselines sum to the org baseline in every fit month.
    rec = fc.reconciliation
    n_dirs = fc.director["director"].nunique()
    assert len(rec) == 3
    for col in [c for c in rec.columns if c.startswith("rounding_diff")]:
        assert (rec[col].abs() <= 0.005 * n_dirs + 1e-9).all()
    for col in [c for c in rec.columns if c.startswith("unrounded_diff")]:
        assert (rec[col].abs() < 1e-6).all()
    assert "Unallocated" in set(fc.director["director"])


def test_spike_goes_to_upper_band_not_baseline(run):
    # 20 days at 10, plus 2 spike days at 100, in each of June and July.
    rows = []
    for month in ("2026-06", "2026-07"):
        rows += daily_rows(month, 20, [10.0] * 18 + [100.0, 100.0])
    res = run(rows, as_of="2026-08-05")
    hist = res.forecast.history.set_index("month")
    cap = res.forecast.user_caps.iloc[0]["cap"]
    assert cap < 100
    assert (hist["spike"] > 0).all()
    org = res.forecast.org
    assert org["baseline_forecast"].iloc[0] == pytest.approx(hist["baseline"].mean())
    ratio = (hist["spike"] / hist["baseline"]).mean()
    assert org["upper_band"].iloc[0] == pytest.approx(org["baseline_forecast"].iloc[0] * (1 + ratio))
