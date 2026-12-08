"""Write the two report outputs: the Excel workbook and the PDF readout."""

from __future__ import annotations

import logging
import os
from pathlib import Path

from .readout import ReportInputs, headline
from .visuals import write_pdf
from .workbook import write_excel

log = logging.getLogger(__name__)

XLSX_NAME = "copilot_finops_report.xlsx"
PDF_NAME = "copilot_finops_report.pdf"


def write_report(inp: ReportInputs, out_dir: Path) -> dict[str, Path]:
    """Write copilot_finops_report.xlsx and copilot_finops_report.pdf to out_dir.

    Both files are written under temporary names and renamed only when both
    are finished, so a failed run never leaves a partial report behind.
    """
    out_dir.mkdir(parents=True, exist_ok=True)
    h = headline(inp)
    paths = {"xlsx": out_dir / XLSX_NAME, "pdf": out_dir / PDF_NAME}
    tmp = {k: p.with_name(f".tmp-{p.name}") for k, p in paths.items()}
    try:
        write_excel(inp, tmp["xlsx"], h)
        write_pdf(inp, tmp["pdf"], h)
        for k in paths:
            os.replace(tmp[k], paths[k])
    finally:
        for t in tmp.values():
            t.unlink(missing_ok=True)
    log.info("Wrote report to %s", out_dir)
    return paths
