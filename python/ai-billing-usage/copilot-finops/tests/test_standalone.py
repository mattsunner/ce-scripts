"""The generated single-file script must be current and produce the same results as the package."""

from __future__ import annotations

import shutil
import subprocess
import sys
from datetime import date
from pathlib import Path

import pandas as pd

from conftest import ROOT
from finops.synthetic import write_usage_csv

import build_standalone
import copilot_finops

STANDALONE = ROOT / "dist" / "copilot_finops_standalone.py"


def test_standalone_is_up_to_date():
    assert STANDALONE.exists(), "Run: python build_standalone.py"
    assert STANDALONE.read_text(encoding="utf-8") == build_standalone.build(), (
        "dist/copilot_finops_standalone.py is out of date. Run: python build_standalone.py"
    )


def test_standalone_matches_package(tmp_path: Path):
    csv = write_usage_csv(tmp_path / "usage.csv", start="2026-06-01", end="2026-10-12", n_users=10, seed=5)
    args = ["--input", str(csv), "--as-of", "2026-10-12", "--log-level", "WARNING"]

    assert copilot_finops.main([*args, "--output-dir", str(tmp_path / "pkg")]) == 0

    # Run the standalone copy alone in an empty folder, isolated from the project.
    iso = tmp_path / "client"
    iso.mkdir()
    shutil.copy(STANDALONE, iso / STANDALONE.name)
    proc = subprocess.run(
        [sys.executable, "-I", STANDALONE.name, *args, "--output-dir", str(tmp_path / "single")],
        cwd=iso, capture_output=True, text=True,
    )
    assert proc.returncode == 0, proc.stderr

    run_date = date.today().isoformat()
    pkg = tmp_path / "pkg" / run_date
    one = tmp_path / "single" / run_date
    assert sorted(p.name for p in one.iterdir()) == sorted(p.name for p in pkg.iterdir())
    pkg_sheets = pd.read_excel(pkg / "copilot_finops_report.xlsx", sheet_name=None, header=None)
    one_sheets = pd.read_excel(one / "copilot_finops_report.xlsx", sheet_name=None, header=None)
    assert list(pkg_sheets) == list(one_sheets)
    for name in pkg_sheets:
        pd.testing.assert_frame_equal(pkg_sheets[name], one_sheets[name], obj=name)
    assert (one / "copilot_finops_report.pdf").stat().st_size > 10_000
