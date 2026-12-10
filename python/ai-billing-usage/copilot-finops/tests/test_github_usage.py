"""GitHub REST API source: headers, dates, AI SKU split, reconciliation, polling, downloads. No network."""

from __future__ import annotations

import gzip
import io
import json
import logging
import zipfile
from datetime import date
from pathlib import Path

import pandas as pd
import pytest

from conftest import ROOT
from finops.config import load_config
from finops.github_usage import (
    ROLE_MESSAGE, ExportFailedError, ExportTimeoutError, GitHubAuthError, GitHubBillingClient, HttpResponse,
    NormalizedExport, combine, decode_download, fetch_usage, is_ai_sku, normalize_export, parse_dates,
    read_csv_bytes, reconcile_ai,
)

import copilot_finops

TOKEN = "ghp_FAKEtoken1234567890abcdefSECRET"
API = "https://api.github.com"

DETAILED_CSV = """Usage At,Login,Product,SKU,Quantity,Unit Type,Price Per Unit,Gross Amount,Discount Amount,Net Amount,Organization Name,Repository Name,Cost Center,Workflow Path
2026-06-01,alice,copilot,copilot_for_business,1,user-months,19,19,0,19,acme,acme/web,CC-1,
2026-06-02T10:00:00Z,bob,actions,actions_linux,100,minutes,0.008,0.8,0,0.8,acme,acme/api,CC-2,.github/workflows/ci.yml
2026-06-03,alice,copilot,Copilot AI Credits,250,ai-credits,0.04,10,0,10,acme,acme/web,CC-1,
2026-07-01,alice,copilot,copilot_for_business,1,user-months,19,19,0,19,acme,acme/web,CC-1,
2026-07-02,bob,ghas,ghas_committers,1,committers,49,49,0,49,acme,,CC-2,
2026-07-03,bob,copilot,Copilot AI Credits,100,ai-credits,0.04,4,0,4,acme,acme/api,CC-2,
"""

AI_CSV = """date,userName,user_id,product,sku,model,quantity,unit_type,applied_cost_per_quantity,gross_amount,discount_amount,net_amount,total_monthly_quota,organization,app_client_id,repository,cost_center_name,aic_quantity,aic_gross_amount,Input Tokens,outputTokens,image_input,image_output,cache_read_tokens,cache_write
6/3/2026,alice,1,copilot,copilot_ai_credit,gpt-5,250,ai-credits,0.04,10,0,10,300,acme,vscode,acme/web,CC-1,0,0,1000,200,0,0,500,50
2026-07-03T08:00:00Z,bob,2,copilot,copilot_ai_credit,claude-sonnet-5-5,100,ai-credits,0.04,4.5,0,4.5,300,acme,cli,acme/api,CC-2,0,0,800,100,0,0,300,20
"""


def _gz(text: str) -> bytes:
    return gzip.compress(text.encode("utf-8"))


def _zip(files: dict[str, str]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, text in files.items():
            zf.writestr(name, text)
    return buf.getvalue()


# ---------------------------------------------------------------- headers, dates, SKUs

def test_header_normalization_and_aliases(caplog):
    raw = pd.DataFrame({"usageAt": ["2026-06-01"], "Login": ["alice"], "Repository Name": ["acme/web"],
                        "Cache Read Tokens": ["5"], "outputTokens": ["7"], "Net Amount": ["$1,234.50"],
                        "priceperunit": ["0.04"], "Workflow Path": ["x.yml"]})
    cfg = load_config()
    with caplog.at_level(logging.WARNING):
        ne = normalize_export(raw, "detailed", cfg["api"]["aliases"])
    row = ne.frame.iloc[0]
    assert row["date"] == "2026-06-01" and row["username"] == "alice" and row["repository"] == "acme/web"
    assert row["cache_read"] == 5 and row["output"] == 7 and row["net_amount"] == 1234.5
    assert list(ne.frame.columns)[:3] == ["date", "username", "user_id"]
    assert ne.unmapped == {"priceperunit": 1, "workflow_path": 1}  # unknown spelling is reported, not guessed
    assert "user_id" in ne.filled_blank and "model" in ne.filled_blank
    assert "workflow_path" in caplog.text and "added blank" in caplog.text


def test_alias_map_is_extendable_from_config():
    raw = pd.DataFrame({"Usage Day": ["2026-06-01"], "Seat Holder": ["alice"]})
    ne = normalize_export(raw, "detailed", {"usage_day": "date", "Seat Holder": "username"})
    assert ne.frame.iloc[0]["date"] == "2026-06-01" and ne.frame.iloc[0]["username"] == "alice"


def test_two_headers_for_one_column_fill_each_other():
    raw = pd.DataFrame({"date": ["2026-06-01", ""], "usage_at": ["2026-06-09", "2026-06-02"]})
    ne = normalize_export(raw, "detailed", {"usage_at": "date"})
    assert list(ne.frame["date"]) == ["2026-06-01", "2026-06-02"]


def test_mixed_date_formats():
    s = pd.Series(["2026-06-01", "2026-06-01T23:30:00Z", "2026-06-01T20:00:00-05:00", "6/3/2026",
                   "06/04/2026 13:00", "2026-06-05 10:00:00", "not a date", "", None])
    out, failed = parse_dates(s)
    assert list(out[:6]) == ["2026-06-01", "2026-06-01", "2026-06-02", "2026-06-03", "2026-06-04", "2026-06-05"]
    assert list(failed) == [False] * 6 + [True, False, False]


def test_date_failures_are_counted_with_samples():
    ne = normalize_export(pd.DataFrame({"date": ["2026-06-01", "31.06.2026", "soon"]}), "ai_credit", {})
    assert ne.date_failures == 2 and ne.date_samples == ["31.06.2026", "soon"]
    assert list(ne.frame["date"]) == ["2026-06-01", "31.06.2026", "soon"]  # raw kept so the report counts them


def test_ai_sku_detection_both_styles():
    s = pd.Series(["copilot_ai_credit", "Copilot AI Credits", "copilotAiCredit", "copilot_premium_request",
                   "Copilot Premium Requests", "copilot_for_business", "Actions Linux", "ghas_committers", None])
    assert list(is_ai_sku(s)) == [True, True, True, True, True, False, False, False, False]


# ---------------------------------------------------------------- combine and reconcile

def _norm(text: str, rt: str) -> NormalizedExport:
    return normalize_export(read_csv_bytes(text.encode()), rt, load_config()["api"]["aliases"])


def test_combine_does_not_double_count_ai_rows():
    det, ai = _norm(DETAILED_CSV, "detailed"), _norm(AI_CSV, "ai_credit")
    combined, by_source = combine({"detailed": det, "ai_credit": ai})
    assert len(combined) == 4 + 2
    assert combined["net_amount"].sum() == pytest.approx(19 + 0.8 + 19 + 49 + 10 + 4.5)
    ai_rows = combined[is_ai_sku(combined["sku"])]
    assert list(ai_rows["username"]) == ["alice", "bob"]  # "userName" header aliased, not left blank
    assert set(ai_rows["sku"]) == {"copilot_ai_credit"}  # all AI rows came from the ai_credit export
    assert set(combined["sku"]) >= {"copilot_for_business", "actions_linux", "ghas_committers"}
    det_row = by_source.set_index("report_type").loc["detailed"]
    assert (det_row["rows_in_export"], det_row["rows_used"], det_row["rows_not_used"]) == (6, 4, 2)


def test_combine_without_ai_credit_keeps_detailed_ai_rows():
    combined, _ = combine({"detailed": _norm(DETAILED_CSV, "detailed")})
    assert len(combined) == 6


def test_reconciliation_table():
    det, ai = _norm(DETAILED_CSV, "detailed"), _norm(AI_CSV, "ai_credit")
    rec = reconcile_ai(det.frame, ai.frame, tolerance_usd=1.0)
    assert list(rec["month"]) == ["2026-06", "2026-07"]
    assert list(rec["detailed_ai_net_amount"]) == [10.0, 4.0]
    assert list(rec["ai_credit_net_amount"]) == [10.0, 4.5]
    assert list(rec["difference_usd"]) == [0.0, 0.5]
    assert list(rec["within_tolerance"]) == [True, True]
    assert not reconcile_ai(det.frame, ai.frame, tolerance_usd=0.25)["within_tolerance"].iloc[1]


# ---------------------------------------------------------------- downloads

def test_gzip_zip_and_plain_downloads():
    assert decode_download(b"a,b\n1,2\n", "x.csv") == [("x.csv", b"a,b\n1,2\n")]
    assert decode_download(_gz("a,b\n1,2\n"), "x.csv.gz") == [("x.csv", b"a,b\n1,2\n")]
    parts = decode_download(_zip({"one.csv": "a\n1\n", "dir/two.csv": "a\n2\n", "__MACOSX/._one.csv": "junk"}))
    assert [n for n, _ in parts] == ["one.csv", "dir/two.csv"]
    assert decode_download(gzip.compress(_zip({"one.csv": "a\n1\n"}))) == [("one.csv", b"a\n1\n")]  # zip in gzip
    df = read_csv_bytes(b"\xef\xbb\xbfdate,quantity\n2026-06-01,007\n")
    assert list(df.columns) == ["date", "quantity"] and df.iloc[0]["quantity"] == "007"  # BOM stripped, text kept


# ---------------------------------------------------------------- fake API

class FakeClock:
    def __init__(self) -> None:
        self.now = 0.0
        self.sleeps: list[float] = []

    def time(self) -> float:
        return self.now

    def sleep(self, s: float) -> None:
        self.sleeps.append(s)
        self.now += s


def monthly(text: str, wrap=gzip.compress):
    """Download builder: only the CSV rows dated inside the export's window, like the real API."""
    def build(start: str, end: str) -> bytes:
        df = read_csv_bytes(text.encode())
        d = pd.to_datetime(df.iloc[:, 0], format="mixed", utc=True).dt.strftime("%Y-%m-%d")
        return wrap(df[(d >= start) & (d <= end)].to_csv(index=False).encode())
    return build


class FakeGitHub:
    """Minimal enterprise billing reports API with signed storage download URLs.

    files maps report_type to download bytes, or to a function of (start, end) returning them.
    Like the real API it rejects detailed exports longer than 31 days and allows one export in progress
    at a time (409). An export moves through its statuses each time it is polled.
    """

    def __init__(self, files: dict, statuses: list[str] | None = None) -> None:
        self.files = files
        self.statuses = statuses or ["processing", "completed"]
        self.exports: dict[str, dict] = {}
        self.calls: list[tuple[str, str, dict]] = []
        self.polls: dict[str, int] = {}
        self.fail_next: list[HttpResponse] = []

    def __call__(self, method, url, headers, body, timeout):
        self.calls.append((method, url, dict(headers)))
        if self.fail_next:
            return self.fail_next.pop(0)
        base = f"{API}/enterprises/acme/settings/billing/reports"
        if url.startswith("https://storage.example.com/"):
            exp = self.exports[url.split("/")[3]]
            f = self.files[exp["report_type"]]
            return HttpResponse(200, {}, f(exp["start_date"], exp["end_date"]) if callable(f) else f)
        if method == "POST" and url == base:
            req = json.loads(body)
            days = (pd.Timestamp(req["end_date"]) - pd.Timestamp(req["start_date"])).days + 1
            if req["report_type"] == "detailed" and days > 31:
                return HttpResponse(400, {}, b'{"message": "Date range exceeds maximum of 31 days for detailed reports"}')
            if any(e["status"] in ("queued", "processing", "pending") for e in self.exports.values()):
                return HttpResponse(409, {}, b'{"message": "A usage report export is already in progress"}')
            rid = f"00000000-0000-0000-0000-{len(self.exports):012d}"
            self.exports[rid] = {"id": rid, "report_type": req["report_type"], "start_date": req["start_date"],
                                 "end_date": req["end_date"], "status": "queued", "created_at": "2026-12-01T00:00:00Z"}
            return HttpResponse(202, {}, json.dumps({"id": rid, "status": "queued"}).encode())
        if method == "GET" and url == base:
            return HttpResponse(200, {}, json.dumps({"reports": list(self.exports.values())}).encode())
        if method == "GET" and url.startswith(base + "/"):
            rid = url.rsplit("/", 1)[-1]
            n = self.polls.get(rid, 0)
            self.polls[rid] = n + 1
            exp = self.exports[rid]
            exp["status"] = self.statuses[min(n, len(self.statuses) - 1)]
            if exp["status"] == "completed":
                exp["download_urls"] = [f"https://storage.example.com/{rid}/{exp['report_type']}/part1?sig=abc"]
            return HttpResponse(200, {}, json.dumps(exp).encode())
        return HttpResponse(404, {}, b'{"message": "Not Found"}')


def _client(fake: FakeGitHub, clock: FakeClock) -> GitHubBillingClient:
    return GitHubBillingClient(API, "2026-03-10", "acme", TOKEN, transport=fake, sleep=clock.sleep, clock=clock.time)


def test_polling_processing_then_completed():
    clock = FakeClock()
    fake = FakeGitHub({}, ["queued", "processing", "pending", "processing", "processing", "completed"])
    client = _client(fake, clock)
    rid = client.create_export("detailed", "2026-11-01", "2026-11-30")["id"]
    info = client.wait_for_export(rid, timeout_s=1800)
    assert info["status"] == "completed"
    assert clock.sleeps == [10, 20, 40, 60, 60]


def test_polling_failure_status():
    clock = FakeClock()
    fake = FakeGitHub({}, ["processing", "failed"])
    client = _client(fake, clock)
    rid = client.create_export("detailed", "2026-11-01", "2026-11-30")["id"]
    with pytest.raises(ExportFailedError, match="failed"):
        client.wait_for_export(rid, timeout_s=1800)


def test_polling_timeout():
    clock = FakeClock()
    client = _client(FakeGitHub({}, ["processing"]), clock)
    rid = client.create_export("detailed", "2026-11-01", "2026-11-30")["id"]
    with pytest.raises(ExportTimeoutError):
        client.wait_for_export(rid, timeout_s=100)
    assert sum(clock.sleeps) == pytest.approx(100)
    assert clock.sleeps == [10, 20, 40, 30]


def test_retries_honor_retry_after_then_give_up():
    clock = FakeClock()
    fake = FakeGitHub({})
    fake.fail_next = [HttpResponse(429, {"retry-after": "7"}, b""), HttpResponse(503, {}, b"")]
    client = _client(fake, clock)
    assert client.list_exports() == []
    assert clock.sleeps == [7.0, 4.0]
    fake.fail_next = [HttpResponse(502, {}, b"")] * 4
    with pytest.raises(Exception, match="HTTP 502 after 4 attempts"):
        client.list_exports()


def test_auth_failure_names_the_role():
    fake = FakeGitHub({})
    fake.fail_next = [HttpResponse(403, {}, b'{"message": "Must have admin rights"}')]
    with pytest.raises(GitHubAuthError) as exc:
        _client(fake, FakeClock()).list_exports()
    assert "billing manager" in str(exc.value) and ROLE_MESSAGE in str(exc.value)
    assert TOKEN not in str(exc.value)


def test_token_only_sent_to_api_host():
    fake = FakeGitHub({"detailed": _gz(DETAILED_CSV)}, ["completed"])
    clock = FakeClock()
    client = _client(fake, clock)
    rid = client.create_export("detailed", "2026-11-01", "2026-11-30")["id"]
    info = client.wait_for_export(rid, 60)
    client.download(info["download_urls"][0])
    for _m, url, headers in fake.calls:
        sent = any(TOKEN in v for v in headers.values())
        assert sent == url.startswith(API), url
        if url.startswith(API):
            assert headers["X-GitHub-Api-Version"] == "2026-03-10"
            assert headers["Accept"] == "application/vnd.github+json"


# ---------------------------------------------------------------- end to end

def _cfg(tmp_path: Path):
    return load_config(overrides={"api": {"enterprise": "acme", "cache_dir": str(tmp_path / "cache")}})


def test_fetch_usage_caches_and_reuses(tmp_path, monkeypatch, caplog):
    monkeypatch.setenv("GITHUB_TOKEN", TOKEN)
    fake = FakeGitHub({"detailed": monthly(DETAILED_CSV, lambda b: _zip({"usage.csv": b.decode()})),
                       "ai_credit": monthly(AI_CSV)})
    clock = FakeClock()
    with caplog.at_level(logging.DEBUG):
        pull = fetch_usage(_cfg(tmp_path), None, "2026-06-01", "2026-11-30", transport=fake, sleep=clock.sleep,
                           clock=clock.time)
    assert len(pull.frame) == 6
    src = dict(pull.quality["dq_source"].values)
    assert src["Data source"] == "api" and src["Report types"] == "detailed, ai_credit"
    assert src["Exports"] == "12 (12 new export)"
    exports = pull.quality["dq_source_exports"]
    assert len(exports) == 12 and set(exports["loaded_from"]) == {"new export"}
    assert list(exports["start_date"][:6]) == ["2026-06-01", "2026-07-01", "2026-08-01", "2026-09-01",
                                               "2026-10-01", "2026-11-01"]
    assert exports["export_id"].str.startswith("0000").all()
    assert set(exports["created_at"]) == {"2026-12-01T00:00:00Z"}
    assert list(pull.quality["dq_ai_reconciliation"]["difference_usd"]) == [0.0, 0.5]
    assert (tmp_path / "cache" / "detailed_2026-06-01_2026-06-30" / "part-001.zip").exists()
    assert (tmp_path / "cache" / "ai_credit_2026-11-01_2026-11-30" / "part-001.csv.gz").exists()
    # One export at a time, as GitHub requires: the fake answers 409 otherwise and none was needed here.
    assert "already in progress" not in caplog.text

    # Second run: served from the cache with no API calls and no token needed.
    monkeypatch.delenv("GITHUB_TOKEN")
    calls = len(fake.calls)
    again = fetch_usage(_cfg(tmp_path), None, "2026-06-01", "2026-11-30", transport=fake, sleep=clock.sleep,
                        clock=clock.time)
    assert len(fake.calls) == calls and len(again.frame) == 6
    assert set(again.quality["dq_source_exports"]["loaded_from"]) == {"cache"}

    # Refresh: new exports are requested even though completed ones exist.
    monkeypatch.setenv("GITHUB_TOKEN", TOKEN)
    before = len(fake.exports)
    fetch_usage(_cfg(tmp_path), None, "2026-06-01", "2026-11-30", refresh=True, transport=fake,
                sleep=clock.sleep, clock=clock.time)
    assert len(fake.exports) == before + 12

    # Without refresh and with the cache gone, a completed export in the list is reused.
    import shutil
    shutil.rmtree(tmp_path / "cache")
    before = len(fake.exports)
    reused = fetch_usage(_cfg(tmp_path), None, "2026-06-01", "2026-11-30", transport=fake, sleep=clock.sleep,
                         clock=clock.time)
    assert len(fake.exports) == before
    assert set(reused.quality["dq_source_exports"]["loaded_from"]) == {"reused export"}

    for f in (tmp_path / "cache").rglob("*"):
        if f.is_file():
            data = f.read_bytes()
            assert TOKEN.encode() not in data and b"sig=" not in data, f
    assert TOKEN not in caplog.text


def test_missing_token_is_a_clear_error(tmp_path, monkeypatch):
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    with pytest.raises(GitHubAuthError, match="GITHUB_TOKEN is not set"):
        fetch_usage(_cfg(tmp_path), None, "2026-06-01", "2026-11-30", transport=FakeGitHub({}))


def test_cli_api_run_end_to_end(tmp_path, monkeypatch, caplog):
    monkeypatch.setenv("GITHUB_TOKEN", TOKEN)
    fake = FakeGitHub({"detailed": monthly(DETAILED_CSV), "ai_credit": monthly(AI_CSV)})
    clock = FakeClock()
    real = copilot_finops.fetch_usage

    def fetch(cfg, enterprise, start, end, refresh=False, token=None):
        assert (start, end) == ("2026-06-01", "2026-08-15")  # defaults: data_start_date and --as-of
        cfg["api"]["cache_dir"] = str(tmp_path / "cache")
        return real(cfg, enterprise, start, end, refresh, transport=fake, sleep=clock.sleep, clock=clock.time,
                    token=token)

    monkeypatch.setattr(copilot_finops, "fetch_usage", fetch)
    with caplog.at_level(logging.DEBUG):
        rc = copilot_finops.main(["--source", "api", "--enterprise", "acme", "--as-of", "2026-08-15",
                                  "--output-dir", str(tmp_path / "out"), "--log-level", "DEBUG"])
    assert rc == 0
    run = tmp_path / "out" / date.today().isoformat()
    assert sorted(p.name for p in run.iterdir()) == ["copilot_finops_report.pdf", "copilot_finops_report.xlsx",
                                                      "input_data.csv"]
    inp = pd.read_csv(run / "input_data.csv", dtype=str)
    assert len(inp) == 6 and list(inp.columns[:2]) == ["date", "username"]
    dq = pd.read_excel(run / "copilot_finops_report.xlsx", sheet_name="Data_Quality", header=None)
    cells = set(dq.astype(str).values.ravel())
    for title in ("Data source", "Rows by source", "Rows with blank username by month",
                  "AI consumption net_amount by month: detailed vs ai_credit export"):
        assert title in cells
    assert "api" in cells
    summary = pd.read_excel(run / "copilot_finops_report.xlsx", sheet_name="Summary", header=None)
    assert any("GitHub API enterprise usage exports" in str(v) for v in summary.values.ravel())
    for f in run.iterdir():
        assert TOKEN.encode() not in f.read_bytes(), f
    assert TOKEN not in caplog.text


def test_cache_folder_is_gitignored():
    assert "cache/" in (ROOT / ".gitignore").read_text().splitlines()


# ---------------------------------------------------------------- in-script token (testing only)

def test_script_token_variable_is_used_and_never_logged(tmp_path, monkeypatch, caplog):
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    monkeypatch.setattr(copilot_finops, "GITHUB_TOKEN", TOKEN)
    fake = FakeGitHub({"detailed": monthly(DETAILED_CSV), "ai_credit": monthly(AI_CSV)})
    clock = FakeClock()
    real = copilot_finops.fetch_usage

    def fetch(cfg, enterprise, start, end, refresh=False, token=None):
        cfg["api"]["cache_dir"] = str(tmp_path / "cache")
        return real(cfg, enterprise, start, end, refresh, transport=fake, sleep=clock.sleep, clock=clock.time,
                    token=token)

    monkeypatch.setattr(copilot_finops, "fetch_usage", fetch)
    with caplog.at_level(logging.DEBUG):
        rc = copilot_finops.main(["--source", "api", "--enterprise", "acme", "--as-of", "2026-08-15",
                                  "--output-dir", str(tmp_path / "out"), "--log-level", "DEBUG"])
    assert rc == 0
    api_calls = [h for _m, url, h in fake.calls if url.startswith(API)]
    assert api_calls and all(h["Authorization"] == f"Bearer {TOKEN}" for h in api_calls)
    assert "GITHUB_TOKEN variable in the script" in caplog.text
    assert TOKEN not in caplog.text
    import os
    assert "GITHUB_TOKEN" not in os.environ  # passed directly, never put in the environment
    for f in [*(tmp_path / "out").rglob("*"), *(tmp_path / "cache").rglob("*")]:
        if f.is_file():
            assert TOKEN.encode() not in f.read_bytes(), f


def test_script_token_variable_wins_over_environment(monkeypatch):
    from finops.github_usage import get_token
    monkeypatch.setenv("GITHUB_TOKEN", "env-token")
    assert get_token("script-token") == "script-token"
    assert get_token("") == "env-token" and get_token(None) == "env-token"


def test_missing_token_message_points_at_lookalike_names(monkeypatch):
    from finops.github_usage import get_token
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    monkeypatch.setenv("GITHUB_TOKEN ", "x")  # cmd: set GITHUB_TOKEN =x
    with pytest.raises(GitHubAuthError) as exc:
        get_token()
    assert "'GITHUB_TOKEN '" in str(exc.value) and "$env:GITHUB_TOKEN" in str(exc.value)


def test_committed_scripts_have_no_token():
    """The in-script token is for local testing only; it must never be committed or shipped."""
    import re
    for path in (ROOT / "copilot_finops.py", ROOT / "dist" / "copilot_finops_standalone.py"):
        assert re.search(r'^GITHUB_TOKEN = ""$', path.read_text(encoding="utf-8"), re.M), (
            f"{path.name}: set GITHUB_TOKEN back to \"\" before committing")


# ---------------------------------------------------------------- HTTPS verification

def test_certificate_failure_stops_at_once_with_fix(monkeypatch):
    import ssl
    import urllib.error
    import urllib.request
    from finops import github_usage

    class Opener:
        def open(self, req, timeout):
            raise urllib.error.URLError(ssl.SSLCertVerificationError(
                1, "[SSL: CERTIFICATE_VERIFY_FAILED] certificate verify failed: unable to get local issuer certificate"))

    monkeypatch.setattr(urllib.request, "build_opener", lambda *a: Opener())
    clock = FakeClock()
    client = GitHubBillingClient(API, "2026-03-10", "acme", TOKEN, transport=github_usage.make_urllib_transport(),
                                 sleep=clock.sleep, clock=clock.time)
    with pytest.raises(github_usage.GitHubApiError) as exc:
        client.list_exports()
    assert clock.sleeps == []  # not retried
    msg = str(exc.value)
    assert "api.github.com" in msg and "truststore" in msg and "--ca-bundle" in msg and TOKEN not in msg


def test_ca_bundle_is_added_to_default_trust(tmp_path, monkeypatch):
    import ssl
    from finops.github_usage import ssl_context
    loaded = []
    monkeypatch.setattr(ssl.SSLContext, "load_verify_locations", lambda self, cafile=None, **k: loaded.append(cafile))
    pem = tmp_path / "corp-root.pem"
    pem.write_text("-----BEGIN CERTIFICATE-----\n-----END CERTIFICATE-----\n")
    ctx = ssl_context(str(pem))
    assert loaded[-1] == str(pem)
    assert ctx.verify_mode == ssl.CERT_REQUIRED and ctx.check_hostname
    monkeypatch.setenv("SSL_CERT_FILE", str(pem))
    ssl_context(None)
    assert loaded[-1] == str(pem)
    with pytest.raises(ValueError, match="CA bundle not found"):
        ssl_context(str(tmp_path / "missing.pem"))


def test_export_windows_split_by_calendar_month():
    from finops.github_usage import export_windows
    assert export_windows("2026-06-01", "2026-08-15") == [
        ("2026-06-01", "2026-06-30"), ("2026-07-01", "2026-07-31"), ("2026-08-01", "2026-08-15")]
    assert export_windows("2026-06-20", "2026-07-03") == [("2026-06-20", "2026-06-30"), ("2026-07-01", "2026-07-03")]
    assert export_windows("2026-07-01", "2026-07-31", max_days=10) == [
        ("2026-07-01", "2026-07-10"), ("2026-07-11", "2026-07-20"), ("2026-07-21", "2026-07-30"),
        ("2026-07-31", "2026-07-31")]
    assert export_windows("2026-11-01", "2026-11-30") == [("2026-11-01", "2026-11-30")]


def test_single_month_cache_is_reused_by_a_longer_window(tmp_path, monkeypatch):
    """A one-month run's download is picked up by a later multi-month run for that month."""
    monkeypatch.setenv("GITHUB_TOKEN", TOKEN)
    fake = FakeGitHub({"detailed": monthly(DETAILED_CSV), "ai_credit": monthly(AI_CSV)})
    clock = FakeClock()
    fetch_usage(_cfg(tmp_path), None, "2026-07-01", "2026-07-31", transport=fake, sleep=clock.sleep, clock=clock.time)
    fake.exports.clear()  # nothing left to reuse on the server: June must be new, July from the cache
    pull = fetch_usage(_cfg(tmp_path), None, "2026-06-01", "2026-07-31", transport=fake, sleep=clock.sleep,
                       clock=clock.time)
    origin = pull.quality["dq_source_exports"].set_index(["report_type", "start_date"])["loaded_from"]
    assert origin[("detailed", "2026-07-01")] == "cache" and origin[("detailed", "2026-06-01")] == "new export"
    assert len(pull.frame) == 6


def _pending_export(fake: FakeGitHub, rid: str, rt: str, start: str, end: str) -> None:
    fake.exports[rid] = {"id": rid, "report_type": rt, "start_date": start, "end_date": end, "status": "processing",
                         "created_at": "2026-12-01T00:00:00Z"}


def test_waits_for_someone_elses_export_before_requesting(tmp_path, monkeypatch, caplog):
    monkeypatch.setenv("GITHUB_TOKEN", TOKEN)
    fake = FakeGitHub({"detailed": monthly(DETAILED_CSV), "ai_credit": monthly(AI_CSV)})
    _pending_export(fake, "other-person", "summarized", "2026-01-01", "2026-01-31")
    clock = FakeClock()
    with caplog.at_level(logging.INFO):
        pull = fetch_usage(_cfg(tmp_path), None, "2026-06-01", "2026-07-31", transport=fake, sleep=clock.sleep,
                           clock=clock.time)
    assert len(pull.frame) == 6
    assert "Export other-person (summarized, 2026-01-01 to 2026-01-31) is already in progress" in caplog.text
    assert fake.exports["other-person"]["status"] == "completed"


def test_adopts_in_progress_export_from_an_earlier_run(tmp_path, monkeypatch):
    monkeypatch.setenv("GITHUB_TOKEN", TOKEN)
    fake = FakeGitHub({"detailed": monthly(DETAILED_CSV), "ai_credit": monthly(AI_CSV)})
    _pending_export(fake, "earlier-july", "detailed", "2026-07-01", "2026-07-31")
    clock = FakeClock()
    pull = fetch_usage(_cfg(tmp_path), None, "2026-06-01", "2026-07-31", transport=fake, sleep=clock.sleep,
                       clock=clock.time)
    ex = pull.quality["dq_source_exports"].set_index(["report_type", "start_date"])
    assert ex.loc[("detailed", "2026-07-01"), "export_id"] == "earlier-july"
    assert ex.loc[("detailed", "2026-07-01"), "loaded_from"] == "reused export"
    # Only June detailed and the two ai_credit months were created. June's first request hit 409 while the
    # earlier July export was running; the script waited for it, then retried.
    assert len(fake.exports) == 1 + 3
    assert len(pull.frame) == 6


def test_busy_enterprise_times_out_with_resume_hint(tmp_path, monkeypatch):
    from finops.github_usage import ExportTimeoutError as Timeout
    monkeypatch.setenv("GITHUB_TOKEN", TOKEN)
    fake = FakeGitHub({"detailed": monthly(DETAILED_CSV)}, statuses=["processing"])
    _pending_export(fake, "stuck", "summarized", "2026-01-01", "2026-01-31")
    cfg = _cfg(tmp_path)
    cfg["api"]["poll_timeout_s"] = 120
    clock = FakeClock()
    with pytest.raises(Timeout):
        fetch_usage(cfg, None, "2026-06-01", "2026-06-30", transport=fake, sleep=clock.sleep, clock=clock.time)
