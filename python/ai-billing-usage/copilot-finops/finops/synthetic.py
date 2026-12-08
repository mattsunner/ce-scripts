"""Synthetic Copilot usage data in the CSV export layout, for tests and demos.

The data is random but reproducible (fixed seed). It is not real client data.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd

RAW_COLUMNS: list[str] = [
    "date", "username", "user_id", "product", "sku", "model", "quantity", "unit_type",
    "applied_cost_per_quantity", "gross_amount", "discount_amount", "net_amount",
    "total_monthly_quota", "organization", "app_client_id", "repository", "cost_center_name",
    "aic_quantity", "aic_gross_amount", "input", "output", "image_input", "image_output",
    "cache_read", "cache_write", "Month", "Department", "Cost_Center_Clean",
    "*Rate Efficiency", "*Overage Exposure", "Director",
]

DIRECTORS: dict[str, list[tuple[str, str]]] = {
    "Avery Director": [("Platform Engineering", "CC-100 Platform"), ("SRE", "CC-110 SRE")],
    "Blake Director": [("Data Science", "CC-200 Data"), ("Analytics", "CC-210 Analytics")],
    "Casey Director": [("Mobile", "CC-300 Mobile")],
}
MODELS: list[tuple[str, float]] = [("gpt-5", 1.0), ("claude-sonnet-5-5", 1.2), ("gpt-5-mini", 0.25), ("gemini-3-pro", 0.9)]
REPOS: list[str] = ["web-app", "api-gateway", "data-pipeline", "mobile-client", "infra-terraform", "ml-models"]
CLIENTS: list[str] = ["vscode-chat", "copilot-cli", "coding-agent"]
CREDIT_PRICE = 0.04


def make_usage(
    start: str = "2026-06-01",
    end: str = "2026-11-30",
    n_users: int = 30,
    monthly_growth: float = 0.05,
    seed: int = 7,
    unassigned_users: int = 2,
    late_joiner_share: float = 0.25,
) -> pd.DataFrame:
    """Return synthetic usage rows with the CSV export headers.

    Each user has a typical daily credit level, uses Copilot on about 60% of
    weekdays, and has occasional spike days. unassigned_users users get blank
    Department, Cost_Center_Clean and Director values. About late_joiner_share
    of users start partway through the window, so active user counts grow.
    """
    rng = np.random.default_rng(seed)
    days = pd.date_range(start, end, freq="D")
    join_rng = np.random.default_rng(seed + 1000)
    users = []
    dir_names = list(DIRECTORS)
    for i in range(n_users):
        director = dir_names[i % len(dir_names)]
        dept, cc = DIRECTORS[director][i % len(DIRECTORS[director])]
        if i >= n_users - unassigned_users:
            director = dept = ""
            cc = "CC-999 Legacy"
        users.append({
            "username": f"user{i:03d}", "user_id": str(100000 + i), "director": director,
            "department": dept, "cc": cc, "level": rng.lognormal(3.5, 0.6),
            "joins": days[join_rng.integers(len(days))] if join_rng.random() < late_joiner_share else days[0],
        })
    t0 = days[0]
    rows = []
    for d in days:
        months_in = (d.year - t0.year) * 12 + d.month - t0.month
        growth = (1 + monthly_growth) ** months_in
        weekday = d.weekday() < 5
        for u in users:
            if d < u["joins"] or rng.random() > (0.6 if weekday else 0.08):
                continue
            credits_day = u["level"] * growth * rng.lognormal(0, 0.35)
            if rng.random() < 0.05:
                credits_day *= rng.uniform(4, 10)
            for _ in range(rng.integers(1, 3)):
                model, mult = MODELS[rng.integers(len(MODELS))]
                q = round(credits_day / 2 * mult, 2)
                gross = round(q * CREDIT_PRICE, 4)
                net = round(gross * 0.9, 4)
                inp = int(q / mult * rng.uniform(8000, 12000))
                rows.append({
                    "date": d.strftime("%Y-%m-%d"), "username": u["username"], "user_id": u["user_id"],
                    "product": "copilot", "sku": "copilot_ai_credits", "model": model, "quantity": q,
                    "unit_type": "ai_credits", "applied_cost_per_quantity": CREDIT_PRICE,
                    "gross_amount": gross, "discount_amount": round(gross - net, 4), "net_amount": net,
                    "total_monthly_quota": 300, "organization": "example-org",
                    "app_client_id": CLIENTS[rng.integers(len(CLIENTS))],
                    "repository": f"example-org/{REPOS[rng.integers(len(REPOS))]}",
                    "cost_center_name": u["cc"], "aic_quantity": 0, "aic_gross_amount": 0,
                    "input": inp, "output": int(inp * rng.uniform(0.1, 0.4)),
                    "image_input": int(rng.random() < 0.05) * 1500, "image_output": 0,
                    "cache_read": int(inp * rng.uniform(0.5, 2.0)), "cache_write": int(inp * rng.uniform(0.05, 0.2)),
                    "Month": d.strftime("%b %Y"), "Department": u["department"],
                    "Cost_Center_Clean": u["cc"] if u["director"] else "", "*Rate Efficiency": "",
                    "*Overage Exposure": "", "Director": u["director"],
                })
    return pd.DataFrame(rows, columns=RAW_COLUMNS)


def write_usage_csv(path: str | Path, **kwargs) -> Path:
    """Write make_usage(**kwargs) to a CSV and return the path."""
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    make_usage(**kwargs).to_csv(p, index=False)
    return p


if __name__ == "__main__":
    import argparse

    ap = argparse.ArgumentParser(description="Write a synthetic Copilot usage CSV")
    ap.add_argument("--out", default="sample/usage_sample.csv")
    ap.add_argument("--start", default="2026-06-01")
    ap.add_argument("--end", default="2026-12-07")
    ap.add_argument("--users", type=int, default=40)
    a = ap.parse_args()
    print(write_usage_csv(a.out, start=a.start, end=a.end, n_users=a.users))
