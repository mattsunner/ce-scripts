"""End-to-end output tests and documentation consistency checks."""

from __future__ import annotations

import ast
import re
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from matplotlib.figure import Figure
from openpyxl import load_workbook

from conftest import ROOT
from finops.assumptions import ASSUMPTIONS, P85_INTERPRETATION
from finops.config import load_config
from finops.loaders import CsvSource
from finops.pipeline import run_pipeline
from finops.visuals import CATEGORIES
from finops.synthetic import write_usage_csv

import copilot_finops

SHEETS = [
    "Summary", "Spend_Drivers", "Showback_Director", "Showback_Department", "Showback_CostCenter", "Users", "Models",
    "Repos_Clients", "Tokenomics", "Unit_Economics", "Forecast", "Data_Quality", "Assumptions",
]


@pytest.fixture(scope="module")
def cli_run(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("e2e")
    csv = write_usage_csv(tmp / "usage.csv", start="2026-06-01", end="2026-11-20", n_users=12, seed=1)
    rc = copilot_finops.main([
        "--input", str(csv), "--config", str(ROOT / "config.yaml"), "--as-of", "2026-11-20",
        "--output-dir", str(tmp / "output"), "--log-level", "WARNING",
    ])
    assert rc == 0
    return tmp / "output" / date.today().isoformat()


def _pdf_pages(path: Path) -> int:
    return len(re.findall(rb"/Type\s*/Page[^s]", path.read_bytes()))


def test_only_workbook_and_pdf_written(cli_run: Path):
    assert sorted(p.name for p in cli_run.iterdir()) == ["copilot_finops_report.pdf", "copilot_finops_report.xlsx"]
    wb = load_workbook(cli_run / "copilot_finops_report.xlsx", read_only=True)
    assert wb.sheetnames == SHEETS
    # summary, org forecast, director forecast, 5 unit economics, 9 categories, 3 tokenomics, concentration,
    # quality, method, assumptions (2)
    assert _pdf_pages(cli_run / "copilot_finops_report.pdf") >= 3 + 5 + len(CATEGORIES) + 3 + 2 + 2


def test_pdf_text(tmp_path, monkeypatch):
    """Capture every string drawn on the PDF pages and check the required content."""
    drawn: list[str] = []
    original = Figure.text

    def spy(self, x, y, s, *a, **kw):
        drawn.append(str(s))
        return original(self, x, y, s, *a, **kw)

    monkeypatch.setattr(Figure, "text", spy)
    csv = write_usage_csv(tmp_path / "u.csv", start="2026-06-01", end="2026-09-20", n_users=8, seed=2)
    run_pipeline(CsvSource(csv), load_config(), date(2026, 9, 20), tmp_path / "out")
    text = "\n".join(drawn)
    order = ["Total spend", "Unit economics", "3-month forecast", "Top 5 Directors", "Unallocated spend"]
    positions = [text.index(h) for h in order]
    assert positions == sorted(positions)
    assert P85_INTERPRETATION in _flat(text)
    for title, _key, _sheet in CATEGORIES:
        assert f"Net spend by {title} by month" in text
    assert "Data quality" in text and "Assumptions" in text
    for title in ("What drove the change in net spend", "Spend drivers by Director",
                  "Net cost per active user", "Included credit (quota) utilization", "Model substitution savings",
                  "Month-over-month net spend by product"):
        assert title in text
    assert "Most used model, month to date (2026-09)" in text
    assert "Most used model, latest complete month (2026-08)" in text
    assert "In the latest complete month (2026-08)" in text


def test_pdf_has_monthly_values_per_category(tmp_path):
    from finops.visuals import _top_pivot

    csv = write_usage_csv(tmp_path / "u.csv", start="2026-06-01", end="2026-08-31", n_users=30, seed=4)
    res = run_pipeline(CsvSource(csv), load_config(), date(2026, 9, 1), None)
    df = res.normalized.df
    months = sorted(df["month"].unique())
    for _title, key, _sheet in CATEGORIES:
        piv = _top_pivot(df, key, months)
        assert list(piv.columns) == months
        assert len(piv) <= 8
        # Top members plus Other add back to the monthly total.
        np.testing.assert_allclose(piv.sum().to_numpy(), df.groupby("month")["net_amount"].sum().to_numpy())


def test_cli_rejects_missing_input(tmp_path):
    assert copilot_finops.main(["--input", str(tmp_path / "nope.csv"), "--log-level", "ERROR"]) == 2


def test_cli_csv_source_needs_input(tmp_path):
    assert copilot_finops.main(["--source", "csv", "--log-level", "ERROR"]) == 2


def test_cli_api_source_needs_enterprise(tmp_path):
    assert copilot_finops.main(["--source", "api", "--output-dir", str(tmp_path), "--log-level", "ERROR"]) == 2


# ---------------------------------------------------------------- documentation

def _flat(text: str) -> str:
    return re.sub(r"\s+", " ", text)


def test_p85_interpretation_in_all_places(cli_run: Path):
    docstring = ast.get_docstring(ast.parse((ROOT / "copilot_finops.py").read_text()))
    readme = (ROOT / "README.md").read_text()
    sheet = pd.read_excel(cli_run / "copilot_finops_report.xlsx", sheet_name="Assumptions", header=1)
    for text in (docstring, readme, " ".join(sheet["assumption"])):
        assert P85_INTERPRETATION in _flat(text)


def test_assumption_topics_in_docstring_and_readme():
    docstring = _flat(ast.get_docstring(ast.parse((ROOT / "copilot_finops.py").read_text())))
    readme = _flat((ROOT / "README.md").read_text())
    for topic, _text, _key in ASSUMPTIONS:
        assert topic in docstring, topic
        assert topic in readme, topic


def test_no_em_dashes_or_emojis(cli_run: Path):
    files = [p for p in ROOT.rglob("*") if p.suffix in {".py", ".md", ".yaml", ".txt"} and ".venv" not in p.parts]
    bad = re.compile("[" + chr(0x2013) + chr(0x2014) + chr(0x1F300) + "-" + chr(0x1FAFF) + chr(0x2600) + "-" + chr(0x27BF) + "]")
    offenders = [str(p) for p in files if bad.search(p.read_text(encoding="utf-8"))]
    wb = load_workbook(cli_run / "copilot_finops_report.xlsx", read_only=True)
    for ws in wb:
        for row in ws.iter_rows(values_only=True):
            offenders += [f"{ws.title}: {v}" for v in row if isinstance(v, str) and bad.search(v)]
    assert offenders == []


def test_director_whiskers_survive_cent_rounding(tmp_path):
    """Regression: Director bars rounded to cents could sit above the org lower band and give a negative
    whisker, which made matplotlib raise and left a 2-page PDF behind."""
    csv = write_usage_csv(tmp_path / "u.csv", start="2026-06-01", end="2026-07-10", n_users=15, seed=3)
    r = run_pipeline(CsvSource(csv), load_config(), date(2026, 7, 10), tmp_path / "out")
    assert _pdf_pages(r.paths["pdf"]) >= 3 + 5 + len(CATEGORIES) + 3 + 2 + 2


def test_failing_page_is_replaced_not_fatal(tmp_path, monkeypatch, caplog):
    import finops.visuals as visuals

    def boom(*_a, **_k):
        raise ValueError("simulated drawing failure")

    csv = write_usage_csv(tmp_path / "u.csv", start="2026-06-01", end="2026-09-20", n_users=8, seed=2)
    full = run_pipeline(CsvSource(csv), load_config(), date(2026, 9, 20), tmp_path / "a")
    monkeypatch.setattr(visuals, "page_director_forecast", boom)
    broken = run_pipeline(CsvSource(csv), load_config(), date(2026, 9, 20), tmp_path / "b")
    assert _pdf_pages(broken.paths["pdf"]) == _pdf_pages(full.paths["pdf"])
    assert "Forecast by Director" in caplog.text and "simulated drawing failure" in caplog.text


def test_failed_run_leaves_no_partial_files(tmp_path, monkeypatch):
    import finops.report as report

    def boom(*_a, **_k):
        raise RuntimeError("disk full")

    monkeypatch.setattr(report, "write_pdf", boom)
    csv = write_usage_csv(tmp_path / "u.csv", start="2026-06-01", end="2026-08-20", n_users=5, seed=2)
    with pytest.raises(RuntimeError):
        run_pipeline(CsvSource(csv), load_config(), date(2026, 8, 20), tmp_path / "out")
    assert list((tmp_path / "out").iterdir()) == []


def _multi_product_csv(path: Path) -> Path:
    """Synthetic Copilot usage plus Actions rows with no model, as the detailed API export returns."""
    csv = write_usage_csv(path, start="2026-06-01", end="2026-09-20", n_users=10, seed=5)
    df = pd.read_csv(csv)
    extra = df.sample(frac=0.2, random_state=1).copy()
    extra["product"], extra["sku"], extra["model"] = "actions", "actions_linux", ""
    extra["net_amount"] = extra["net_amount"].abs() * 0.3
    extra["gross_amount"] = extra["net_amount"]
    pd.concat([df, extra]).to_csv(path, index=False)
    return path


def test_most_used_model_and_monthly_unallocated(tmp_path):
    from finops.readout import model_headline, unallocated_monthly_headline

    csv = _multi_product_csv(tmp_path / "u.csv")
    res = run_pipeline(CsvSource(csv), load_config(), date(2026, 9, 20), None)
    df = res.normalized.df
    cfg = load_config()
    ai = df[df["model"] != cfg["labels"]["blank"]]

    class Inp:
        showback = res.showback

    Inp.cfg = cfg
    m = model_headline(Inp)
    for key, month in (("top_model_current", "2026-09"), ("top_model_complete", "2026-08")):
        rows = ai[ai["month"] == month].groupby("model")[["quantity", "net_amount"]].sum()
        top = rows["quantity"].idxmax()
        assert m[key]["month"] == month
        assert m[key]["model"] == top
        assert m[key]["net"] == pytest.approx(rows.loc[top, "net_amount"])
        assert m[key]["credit_share"] == pytest.approx(rows.loc[top, "quantity"] / rows["quantity"].sum())
    assert m["top_model_current_is_partial"] is True

    u = unallocated_monthly_headline(Inp, "2026-08")
    aug = df[df["month"] == "2026-08"]
    expect = aug.loc[aug["director"] == cfg["labels"]["unallocated"], "net_amount"].sum()
    assert u["unallocated_month_net"] == pytest.approx(expect)
    assert u["unallocated_month_share"] == pytest.approx(expect / aug["net_amount"].sum())
    assert unallocated_monthly_headline(Inp, None)["unallocated_month"] is None


def test_summary_sheet_has_model_and_monthly_unallocated_rows(tmp_path):
    csv = _multi_product_csv(tmp_path / "u.csv")
    res = run_pipeline(CsvSource(csv), load_config(), date(2026, 9, 20), tmp_path / "out")
    summary = pd.read_excel(res.paths["xlsx"], sheet_name="Summary", header=None)
    labels = summary[0].astype(str).tolist()
    assert "Most used model, month to date (2026-09)" in labels
    assert "Most used model, latest complete month (2026-08)" in labels
    assert "Unallocated net spend, latest complete month (2026-08)" in labels


def test_product_mom_labels():
    from finops.visuals import _mom_label

    assert _mom_label("2026-08", 110.0, 100.0, set()) == "+10.0%"
    assert _mom_label("2026-08", 90.0, 100.0, set()) == "-10.0%"
    assert _mom_label("2026-09", 50.0, 100.0, {"2026-09"}) == "MTD"
    assert _mom_label("2026-06", 50.0, None, set()) == ""
    assert _mom_label("2026-07", 50.0, 0.0, set()) == "new"
