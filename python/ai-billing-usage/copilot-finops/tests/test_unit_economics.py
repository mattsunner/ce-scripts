"""Unit economics: spend drivers, cost per user distribution, quota utilization, model substitution."""

from __future__ import annotations

import pytest

from conftest import daily_rows, make_row
from finops.unit_economics import DRIVER_COLS, decompose_change, driver_sentence


def _sum(effects):
    return sum(effects)


@pytest.mark.parametrize("args", [
    (100, 10, 1e6, 2500, 150, 12, 1.5e6, 3200),     # everything moves
    (100, 10, 1e6, 2500, 80, 8, 0.7e6, 2000),       # decline
    (0, 0, 0, 0, 50, 5, 1e5, 1000),                 # new group
    (60, 3, 1e5, 1500, 0, 0, 0, 0),                 # group gone
    (100, 10, 0, 2500, 150, 12, 0, 3000),           # tokens missing
    (100, 10, 1e6, 0, 150, 12, 1.2e6, 3000),        # prior credits missing
])
def test_drivers_add_up_exactly(args):
    s0, s1 = args[0], args[4]
    assert _sum(decompose_change(*args)) == pytest.approx(s1 - s0, abs=1e-9)


def test_driver_values_known_case():
    # Users 10 -> 12, tokens per user 100k -> 125k, credits per token unchanged, rate 0.04 -> 0.036.
    s0, u0, t0, c0 = 100.0, 10, 1_000_000, 2500.0
    u1, t1 = 12, 1_500_000
    c1 = c0 * t1 / t0
    s1 = c1 * 0.036
    users, volume, mix, rate = decompose_change(s0, u0, t0, c0, s1, u1, t1, c1)
    assert users == pytest.approx(20.0)            # 2 more users at $10 each
    assert volume == pytest.approx(30.0)           # 25% more tokens per user on $120
    assert mix == pytest.approx(0.0)
    assert rate == pytest.approx(s1 - 150.0)       # cheaper credits
    assert decompose_change(0, 0, 0, 0, 50, 5, 1, 1) == (50, 0.0, 0.0, 0.0)


def test_model_mix_effect_from_pricier_model(run):
    # Same user, same tokens and rate; second month uses a model that costs 2x credits per token.
    rows = daily_rows("2026-06", 30, 1.0, input=1000, output=0, cache_read=0, cache_write=0)
    rows += daily_rows("2026-07", 31, 2.0, input=1000, output=0, cache_read=0, cache_write=0, model="big")
    r = run(rows, "2026-08-02")
    d = r.unit_economics["drivers_org"].iloc[-1]
    assert d["change_from_users_usd"] == pytest.approx(0.0)
    assert d["change_from_rate_usd"] == pytest.approx(0.0, abs=1e-9)
    assert d["change_from_usage_volume_usd"] == pytest.approx(30 * 31 / 30 - 30, rel=1e-9)  # one more day of tokens
    assert d[DRIVER_COLS].sum() == pytest.approx(d["change_usd"])
    assert d["change_from_model_mix_usd"] == pytest.approx(62 - 31)
    assert "model mix" in driver_sentence(d)


def test_drivers_skip_partial_months_and_reconcile_directors(run):
    rows = daily_rows("2026-06", 30, 1.0) + daily_rows("2026-07", 31, 1.5)
    rows += daily_rows("2026-07", 31, 2.0, username="bob", user_id="2", Director="Eve")
    rows += daily_rows("2026-08", 10, 3.0)
    r = run(rows, "2026-08-10")
    org, by_dir = r.unit_economics["drivers_org"], r.unit_economics["drivers_director"]
    assert list(org["month"]) == ["2026-07"]
    assert org.iloc[0]["change_from_users_usd"] == pytest.approx(30.0)  # one new user at $30 per user
    assert by_dir["change_usd"].sum() == pytest.approx(org["change_usd"].sum())
    eve = by_dir[by_dir["director"] == "Eve"].iloc[0]
    assert eve["change_from_users_usd"] == pytest.approx(62.0)


def test_user_cost_percentiles(run):
    rows = []
    for i, total in enumerate([10, 20, 30, 40, 100]):
        rows.append(make_row("2026-06-05", total, username=f"u{i}", user_id=str(i)))
    r = run(rows, "2026-07-01")
    uc = r.unit_economics["user_cost_org"].iloc[0]
    assert uc["cost_per_user_p50"] == pytest.approx(30)
    assert uc["cost_per_user_mean"] == pytest.approx(40)
    assert uc["cost_per_user_max"] == pytest.approx(100)
    assert uc["cost_per_user_p90"] == pytest.approx(76)
    assert bool(uc["complete_month"])


def test_quota_bands_unused_and_overage(run):
    # quota 100 credits; credits = net / 0.04.
    rows = [
        make_row("2026-06-03", 0.4, username="a", user_id="1", total_monthly_quota=100),   # 10 credits: under 25%
        make_row("2026-06-03", 1.6, username="b", user_id="2", total_monthly_quota=100),   # 40: 25 to 50
        make_row("2026-06-03", 3.6, username="c", user_id="3", total_monthly_quota=100),   # 90: 50 to 100
        make_row("2026-06-03", 6.0, username="d", user_id="4", total_monthly_quota=100),   # 150: over
        make_row("2026-06-03", 1.0, username="e", user_id="5", total_monthly_quota=""),    # no quota
    ]
    r = run(rows, "2026-07-01")
    q = r.unit_economics["quota_org"].iloc[0]
    assert [q["users_under_25pct_of_quota"], q["users_25_to_50pct_of_quota"], q["users_50_to_100pct_of_quota"],
            q["users_over_100pct_of_quota"], q["users_with_no_quota"]] == [1, 1, 1, 1, 1]
    assert q["included_credits"] == pytest.approx(400)
    assert q["unused_included_credits"] == pytest.approx(90 + 60 + 10)
    assert q["overage_credits"] == pytest.approx(50)
    assert q["unused_included_value_usd"] == pytest.approx(160 * 0.04)


def _two_model_rows():
    rows = []
    for day in range(1, 31):
        # cheap: $1 per 1M tokens, pricey: $4 per 1M tokens (all token types sum to 1M).
        rows.append(make_row(f"2026-06-{day:02d}", 1.0, model="cheap", input=1_000_000, output=0, cache_read=0, cache_write=0))
        rows.append(make_row(f"2026-06-{day:02d}", 4.0, model="pricey", input=1_000_000, output=0, cache_read=0, cache_write=0))
    return rows


def test_substitution_cheapest_mode(run):
    r = run(_two_model_rows(), "2026-07-01")
    ue = r.unit_economics
    assert ue["substitution_mode"] == "cheapest"
    sub = ue["substitution"]
    assert list(sub["model"]) == ["pricey"]
    row = sub.iloc[0]
    assert row["target_model"] == "cheap"
    assert row["savings_full_shift_usd"] == pytest.approx(30 * 3.0)
    assert row["savings_at_25pct_shift_usd"] == pytest.approx(30 * 3.0 * 0.25)
    summ = ue["substitution_summary"].set_index("shift_share")
    assert summ.loc["25%", "annualized_savings_usd"] == pytest.approx(30 * 3.0 * 0.25 * 12)


def test_substitution_configured_pairs(run):
    r = run(_two_model_rows(), "2026-07-01",
            overrides={"unit_economics": {"substitutions": {"cheap": "pricey"}, "shift_shares": [0.5]}})
    ue = r.unit_economics
    assert ue["substitution_mode"] == "configured"
    assert ue["substitution"].empty  # target is more expensive, so no savings
    assert list(ue["substitution_summary"].columns) == ["shift_share", "month", "monthly_savings_usd", "annualized_savings_usd"]
