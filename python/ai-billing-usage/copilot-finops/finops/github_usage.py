"""Pull billing usage from the GitHub enterprise usage report export API.

Flow for each report type (default detailed and ai_credit) and date window:
  1. Reuse the raw files in the cache folder unless --refresh is given.
  2. Otherwise reuse a completed export with the same report type and window
     from the export list (exports are kept for 31 days), or create one.
  3. Poll the export until it completes, download every file and cache it.
  4. Normalize each export to the report's input schema.
Then AI consumption rows are taken from the ai_credit export and every other
row from the detailed export, so AI credits are never counted twice, and the
two exports are reconciled by month for the Data_Quality sheet.

The token is read from the GITHUB_TOKEN environment variable only. It is sent
only to the configured API host, never logged and never written to disk.
"""

from __future__ import annotations

import gzip
import io
import json
import logging
import os
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any, Callable

import pandas as pd

from .loaders import CsvSource
from .normalize import NUMERIC_COLUMNS, TOKEN_COLUMNS, normalize_headers

log = logging.getLogger(__name__)

# Input schema the report reads. Department, Cost_Center_Clean and Director come
# from mapping.csv, and Month, Rate Efficiency and Overage Exposure are
# recomputed, so the loader does not produce them.
SCHEMA_COLUMNS: list[str] = [
    "date", "username", "user_id", "product", "sku", "model", "quantity", "unit_type",
    "applied_cost_per_quantity", "gross_amount", "discount_amount", "net_amount", "total_monthly_quota",
    "organization", "app_client_id", "repository", "cost_center_name", "aic_quantity", "aic_gross_amount",
    "input", "output", "image_input", "image_output", "cache_read", "cache_write",
]
SCHEMA_NUMERIC: list[str] = [c for c in SCHEMA_COLUMNS if c in NUMERIC_COLUMNS]
SUPPORTED_REPORT_TYPES = ("detailed", "ai_credit")
PENDING_STATUSES = ("processing", "queued", "pending")
COMPLETED_STATUS = "completed"
RETRY_STATUSES = (429, 500, 502, 503, 504)
EXPORT_RETENTION_DAYS = 31
POLL_START_S, POLL_CAP_S = 10.0, 60.0
MAX_RETRY_WAIT_S = 300.0
DATE_FALLBACK_FORMATS = ("%m/%d/%Y", "%m/%d/%Y %H:%M", "%m/%d/%Y %H:%M:%S", "%m/%d/%y")
ROLE_MESSAGE = (
    "The GITHUB_TOKEN user must be an enterprise owner (admin) or billing manager of the enterprise. "
    "A classic personal access token is expected."
)


class GitHubApiError(RuntimeError):
    """A GitHub API call failed in a way retrying will not fix."""

    def __init__(self, message: str, status: int | None = None) -> None:
        super().__init__(message)
        self.status = status


class GitHubAuthError(GitHubApiError):
    """401 or 403 from the API."""


class ExportFailedError(GitHubApiError):
    """The export finished with a status other than completed."""


class ExportTimeoutError(GitHubApiError):
    """The export did not complete within poll_timeout_s."""


# ---------------------------------------------------------------- HTTP transport

@dataclass
class HttpResponse:
    status: int
    headers: dict[str, str]
    body: bytes


class _TransientNetworkError(Exception):
    """Connection reset, DNS failure or socket timeout. Retried like a 5xx."""


class _StripAuthOnHostChange(urllib.request.HTTPRedirectHandler):
    """Drop the Authorization header when a redirect leaves the original host.

    urllib's default handler forwards every header on redirect, which would send
    the token to a storage host if a download redirects there.
    """

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # type: ignore[no-untyped-def]
        new = super().redirect_request(req, fp, code, msg, headers, newurl)
        if new is not None and urllib.parse.urlsplit(newurl).netloc != urllib.parse.urlsplit(req.full_url).netloc:
            for key in [k for k in new.headers if k.lower() == "authorization"]:
                del new.headers[key]
            new.unredirected_hdrs.pop("Authorization", None)
        return new


Transport = Callable[[str, str, dict[str, str], "bytes | None", float], HttpResponse]

CERT_MESSAGE = (
    "HTTPS certificate verification failed for {host}: {reason}. This usually means a corporate proxy "
    "(for example Zscaler) re-signs HTTPS traffic with a company root certificate that Python does not trust. "
    "Fix it one of two ways, without turning verification off: (1) python -m pip install truststore, so Python "
    "uses the Windows or macOS certificate store; or (2) save the company root certificate as a PEM file and pass "
    "--ca-bundle path\\to\\root.pem (or set api.ca_bundle in config, or the SSL_CERT_FILE environment variable)."
)


def ssl_context(ca_bundle: str | None = None) -> ssl.SSLContext:
    """HTTPS verification context. Verification is never disabled.

    Order: an explicit CA bundle (api.ca_bundle, --ca-bundle, SSL_CERT_FILE or
    REQUESTS_CA_BUNDLE) added to the default trust store; else the operating
    system store through the optional truststore package; else Python's default.
    """
    bundle = ca_bundle or os.environ.get("SSL_CERT_FILE") or os.environ.get("REQUESTS_CA_BUNDLE")
    if bundle:
        path = Path(bundle).expanduser()
        if not path.is_file():
            raise ValueError(f"CA bundle not found: {path}")
        ctx = ssl.create_default_context()
        try:
            ctx.load_verify_locations(cafile=str(path))
        except ssl.SSLError as exc:
            raise ValueError(f"CA bundle {path} is not a PEM certificate file: {exc}") from None
        log.info("Verifying HTTPS with the default trust store plus %s", path)
        return ctx
    try:
        import truststore  # optional: verifies with the OS certificate store, as browsers do
    except ImportError:
        return ssl.create_default_context()
    log.info("Verifying HTTPS with the operating system certificate store (truststore)")
    return truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)


def _is_cert_error(exc: BaseException) -> bool:
    reason = getattr(exc, "reason", exc)
    return isinstance(reason, ssl.SSLCertVerificationError) or "CERTIFICATE_VERIFY_FAILED" in str(reason)


def make_urllib_transport(ca_bundle: str | None = None) -> Transport:
    """Standard-library HTTP transport. HTTP error statuses are returned, not raised.

    Certificate failures raise GitHubApiError at once: retrying cannot fix them.
    """
    opener = urllib.request.build_opener(_StripAuthOnHostChange,
                                         urllib.request.HTTPSHandler(context=ssl_context(ca_bundle)))

    def transport(method: str, url: str, headers: dict[str, str], body: bytes | None, timeout: float) -> HttpResponse:
        req = urllib.request.Request(url, data=body, method=method, headers=headers)
        try:
            with opener.open(req, timeout=timeout) as resp:
                return HttpResponse(resp.status, {k.lower(): v for k, v in resp.headers.items()}, resp.read())
        except urllib.error.HTTPError as exc:
            hdrs = {k.lower(): v for k, v in (exc.headers.items() if exc.headers else [])}
            return HttpResponse(exc.code, hdrs, exc.read() or b"")
        except (urllib.error.URLError, ssl.SSLError, TimeoutError, ConnectionError) as exc:
            if _is_cert_error(exc):
                reason = getattr(exc, "reason", exc)
                raise GitHubApiError(CERT_MESSAGE.format(host=urllib.parse.urlsplit(url).netloc,
                                                         reason=getattr(reason, "verify_message", None) or reason)
                                     ) from None
            raise _TransientNetworkError(type(exc).__name__ + ": " + str(getattr(exc, "reason", exc))) from None

    return transport


def urllib_transport(method: str, url: str, headers: dict[str, str], body: bytes | None, timeout: float) -> HttpResponse:
    """Transport with the default trust settings, built on first use."""
    global _DEFAULT_TRANSPORT
    if _DEFAULT_TRANSPORT is None:
        _DEFAULT_TRANSPORT = make_urllib_transport()
    return _DEFAULT_TRANSPORT(method, url, headers, body, timeout)


_DEFAULT_TRANSPORT: Transport | None = None


def _api_message(body: bytes) -> str:
    try:
        data = json.loads(body.decode("utf-8"))
        return str(data.get("message", ""))[:300] if isinstance(data, dict) else ""
    except (ValueError, UnicodeDecodeError):
        return ""


# ---------------------------------------------------------------- API client

class GitHubBillingClient:
    """Enterprise billing usage report exports: create, list, get, poll and download."""

    def __init__(self, base_url: str, api_version: str, enterprise: str, token: str,
                 transport: Transport = urllib_transport, sleep: Callable[[float], None] = time.sleep,
                 clock: Callable[[], float] = time.monotonic, max_retries: int = 3,
                 request_timeout_s: float = 120.0) -> None:
        self.base_url = base_url.rstrip("/")
        self.api_host = urllib.parse.urlsplit(self.base_url).netloc
        self.api_version = api_version
        self.enterprise = enterprise
        self._token = token
        self.transport = transport
        self.sleep = sleep
        self.clock = clock
        self.max_retries = max_retries
        self.request_timeout_s = request_timeout_s

    def __repr__(self) -> str:  # never show the token
        return f"GitHubBillingClient(base_url={self.base_url!r}, enterprise={self.enterprise!r})"

    @property
    def _reports_path(self) -> str:
        return f"/enterprises/{urllib.parse.quote(self.enterprise, safe='')}/settings/billing/reports"

    def _headers(self, url: str, has_body: bool) -> dict[str, str]:
        if urllib.parse.urlsplit(url).netloc != self.api_host:
            # Download links on another host (signed storage URLs) get no GitHub headers and never the token.
            return {"User-Agent": "copilot-finops-report"}
        h = {
            "Accept": "application/vnd.github+json",
            "Authorization": f"Bearer {self._token}",
            "X-GitHub-Api-Version": self.api_version,
            "User-Agent": "copilot-finops-report",
        }
        if has_body:
            h["Content-Type"] = "application/json"
        return h

    def _retry_wait(self, resp: HttpResponse | None, attempt: int) -> float:
        if resp is not None:
            ra = resp.headers.get("retry-after")
            if ra:
                try:
                    return min(max(float(ra), 0.0), MAX_RETRY_WAIT_S)
                except ValueError:
                    try:
                        when = parsedate_to_datetime(ra)
                        return min(max((when - datetime.now(timezone.utc)).total_seconds(), 0.0), MAX_RETRY_WAIT_S)
                    except (TypeError, ValueError):
                        pass
            reset = resp.headers.get("x-ratelimit-reset")
            if resp.headers.get("x-ratelimit-remaining") == "0" and reset and reset.isdigit():
                return min(max(int(reset) - time.time(), 0.0) + 1, MAX_RETRY_WAIT_S)
        return float(2 ** (attempt + 1))

    def request(self, method: str, path_or_url: str, payload: dict[str, Any] | None = None) -> HttpResponse:
        """Call the API with retries on 429, 5xx and network errors (up to max_retries, honoring Retry-After)."""
        url = path_or_url if path_or_url.startswith("http") else self.base_url + path_or_url
        what = path_or_url if not path_or_url.startswith("http") else f"download from {urllib.parse.urlsplit(url).netloc}"
        body = json.dumps(payload).encode("utf-8") if payload is not None else None
        for attempt in range(self.max_retries + 1):
            try:
                resp = self.transport(method, url, self._headers(url, body is not None), body, self.request_timeout_s)
            except _TransientNetworkError as exc:
                if attempt >= self.max_retries:
                    raise GitHubApiError(f"{method} {what} failed after {attempt + 1} attempts: {exc}") from None
                wait = self._retry_wait(None, attempt)
                log.warning("%s %s: %s. Retrying in %.0fs", method, what, exc, wait)
                self.sleep(wait)
                continue
            rate_limited_403 = resp.status == 403 and (
                "retry-after" in resp.headers or resp.headers.get("x-ratelimit-remaining") == "0")
            if resp.status in RETRY_STATUSES or rate_limited_403:
                if attempt >= self.max_retries:
                    raise GitHubApiError(f"{method} {what} failed with HTTP {resp.status} after {attempt + 1} "
                                         f"attempts. {_api_message(resp.body)}".strip())
                wait = self._retry_wait(resp, attempt)
                log.warning("%s %s returned HTTP %d. Retrying in %.0fs", method, what, resp.status, wait)
                self.sleep(wait)
                continue
            if resp.status in (401, 403):
                raise GitHubAuthError(f"{method} {what} returned HTTP {resp.status} "
                                      f"({_api_message(resp.body) or 'not authorized'}). {ROLE_MESSAGE}")
            if resp.status >= 400:
                raise GitHubApiError(f"{method} {what} failed with HTTP {resp.status}. {_api_message(resp.body)}".strip(),
                                     status=resp.status)
            return resp
        raise GitHubApiError(f"{method} {what} failed")  # not reached

    def _json(self, resp: HttpResponse) -> Any:
        try:
            return json.loads(resp.body.decode("utf-8")) if resp.body else {}
        except (ValueError, UnicodeDecodeError) as exc:
            raise GitHubApiError(f"Expected JSON from the API, got {len(resp.body)} bytes that do not parse") from exc

    def create_export(self, report_type: str, start: str, end: str) -> dict[str, Any]:
        resp = self.request("POST", self._reports_path, {"report_type": report_type, "start_date": start, "end_date": end})
        data = self._json(resp)
        if not export_id(data):
            raise GitHubApiError(f"Export request for {report_type} returned HTTP {resp.status} with no export id")
        return data

    def get_export(self, report_id: str) -> dict[str, Any]:
        data = self._json(self.request("GET", f"{self._reports_path}/{urllib.parse.quote(report_id, safe='')}"))
        return data if isinstance(data, dict) else {}

    def list_exports(self) -> list[dict[str, Any]]:
        data = self._json(self.request("GET", self._reports_path))
        # The spec does not fix the list shape: accept a bare list or the first list inside an object.
        if isinstance(data, list):
            return [d for d in data if isinstance(d, dict)]
        if isinstance(data, dict):
            for key in ("reports", "exports", "items", "data"):
                if isinstance(data.get(key), list):
                    return [d for d in data[key] if isinstance(d, dict)]
            for v in data.values():
                if isinstance(v, list):
                    return [d for d in v if isinstance(d, dict)]
        return []

    def find_reusable(self, report_type: str, start: str, end: str) -> dict[str, Any] | None:
        """Export with the same report type and window: the newest completed one inside retention, else the
        newest one still in progress (for example left running by an earlier run)."""
        cutoff = datetime.now(timezone.utc) - timedelta(days=EXPORT_RETENTION_DAYS)
        best: dict[str, tuple[datetime, dict[str, Any]]] = {}
        for item in self.list_exports():
            if str(item.get("report_type", "")).lower() != report_type or not export_id(item):
                continue
            if str(item.get("start_date", ""))[:10] != start or str(item.get("end_date", ""))[:10] != end:
                continue
            status = str(item.get("status", "")).lower()
            kind = "done" if status == COMPLETED_STATUS else "running" if status in PENDING_STATUSES else None
            created = _parse_ts(item.get("created_at"))
            if kind is None or (created is not None and created < cutoff):
                continue
            key = created or datetime.min.replace(tzinfo=timezone.utc)
            if kind not in best or key > best[kind][0]:
                best[kind] = (key, item)
        for kind in ("done", "running"):
            if kind in best:
                return best[kind][1]
        return None

    def running_export(self) -> dict[str, Any] | None:
        """Any export of the enterprise still in progress."""
        for item in self.list_exports():
            if str(item.get("status", "")).lower() in PENDING_STATUSES and export_id(item):
                return item
        return None

    def create_export_when_free(self, report_type: str, start: str, end: str, timeout_s: float) -> dict[str, Any]:
        """Create an export, first waiting for any other export in progress.

        The API allows one usage report export in progress per enterprise and
        answers 409 "A usage report export is already in progress" otherwise
        (not in the spec). The wait is bounded by timeout_s.
        """
        deadline = self.clock() + timeout_s
        delay = POLL_START_S
        while True:
            try:
                return self.create_export(report_type, start, end)
            except GitHubApiError as exc:
                if exc.status != 409:
                    raise
            remaining = deadline - self.clock()
            if remaining <= 0:
                raise ExportTimeoutError(f"Another usage report export kept the enterprise busy for {timeout_s:.0f}s, "
                                         f"so the {report_type} export for {start} to {end} was not requested. "
                                         "Rerun later; finished months are cached.")
            other = self.running_export()
            if other is not None:
                log.info("Export %s (%s, %s to %s) is already in progress; GitHub runs one at a time. Waiting for it.",
                         export_id(other), other.get("report_type"), str(other.get("start_date", ""))[:10],
                         str(other.get("end_date", ""))[:10])
                try:
                    self.wait_for_export(export_id(other), remaining)
                except ExportFailedError:
                    pass  # someone else's failed export frees the slot just the same
            else:
                wait = min(delay, remaining)
                log.info("Another export is in progress. Trying again in %.0fs", wait)
                self.sleep(wait)
                delay = min(delay * 2, POLL_CAP_S)

    def wait_for_export(self, report_id: str, timeout_s: float) -> dict[str, Any]:
        """Poll until completed. Backoff starts at 10s, doubles, caps at 60s; any other status fails."""
        deadline = self.clock() + timeout_s
        delay = POLL_START_S
        while True:
            info = self.get_export(report_id)
            status = str(info.get("status", "")).lower()
            if status == COMPLETED_STATUS:
                return info
            if status not in PENDING_STATUSES:
                raise ExportFailedError(f"Export {report_id} ended with status '{status or 'missing'}'. "
                                        "Request a new export with --refresh.")
            remaining = deadline - self.clock()
            if remaining <= 0:
                raise ExportTimeoutError(f"Export {report_id} still '{status}' after {timeout_s:.0f}s. "
                                         "Raise api.poll_timeout_s or rerun later; the export is reused when it completes.")
            wait = min(delay, remaining)
            log.info("Export %s is %s. Checking again in %.0fs", report_id, status, wait)
            self.sleep(wait)
            delay = min(delay * 2, POLL_CAP_S)

    def download(self, url: str) -> bytes:
        return self.request("GET", url).body


def export_id(info: dict[str, Any]) -> str:
    for key in ("id", "report_id", "export_id"):
        if info.get(key):
            return str(info[key])
    return ""


def download_urls(info: dict[str, Any]) -> list[str]:
    urls = info.get("download_urls") or []
    if isinstance(urls, str):
        urls = [urls]
    out = []
    for u in urls:
        if isinstance(u, dict):  # tolerate [{"url": ...}] as well as plain strings
            u = u.get("url") or u.get("download_url")
        if u:
            out.append(str(u))
    return out


def _parse_ts(v: Any) -> datetime | None:
    if not v:
        return None
    ts = pd.to_datetime(str(v), utc=True, errors="coerce")
    return None if pd.isna(ts) else ts.to_pydatetime()


# ---------------------------------------------------------------- downloads and cache

def decode_download(data: bytes, name: str = "download") -> list[tuple[str, bytes]]:
    """Split a download into CSV payloads by magic bytes: gzip, zip (any members) or plain CSV."""
    if data[:2] == b"\x1f\x8b":
        return decode_download(gzip.decompress(data), name.removesuffix(".gz"))
    if data[:4] in (b"PK\x03\x04", b"PK\x05\x06"):
        out: list[tuple[str, bytes]] = []
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            for info in zf.infolist():
                if info.is_dir() or info.filename.startswith("__MACOSX/"):
                    continue
                out += decode_download(zf.read(info), info.filename)
        return out
    return [(name, data)]


def read_csv_bytes(data: bytes) -> pd.DataFrame:
    """Read one CSV payload with every column as text."""
    if not data.strip():
        return pd.DataFrame()
    return pd.read_csv(io.BytesIO(data), dtype=str, keep_default_na=False, na_values=[""], encoding="utf-8-sig")


def _ext(data: bytes) -> str:
    return ".csv.gz" if data[:2] == b"\x1f\x8b" else ".zip" if data[:2] == b"PK" else ".csv"


def export_windows(start: str, end: str, max_days: int = 31) -> list[tuple[str, str]]:
    """Split start..end (inclusive) into calendar-month windows of at most max_days days.

    The API rejects detailed exports longer than 31 days ("Date range exceeds
    maximum of 31 days for detailed reports"), which the spec did not mention.
    """
    out: list[tuple[str, str]] = []
    lo, hi = pd.Timestamp(start), pd.Timestamp(end)
    while lo <= hi:
        month_end = min((lo + pd.offsets.MonthEnd(0)).normalize(), hi)
        piece_end = min(month_end, lo + pd.Timedelta(days=max_days - 1))
        out.append((lo.strftime("%Y-%m-%d"), piece_end.strftime("%Y-%m-%d")))
        lo = piece_end + pd.Timedelta(days=1)
    return out


@dataclass
class ExportPull:
    """One export (one report type and window): identity, where it came from, and its raw rows."""

    report_type: str
    start: str
    end: str
    export_id: str
    created_at: str
    origin: str  # "cache", "reused export" or "new export"
    frame: pd.DataFrame
    files: int = 0


def cache_folder(cache_dir: Path, report_type: str, start: str, end: str) -> Path:
    return Path(cache_dir) / f"{report_type}_{start}_{end}"


def _load_cache(folder: Path) -> tuple[dict[str, Any], list[bytes]] | None:
    meta_path = folder / "export.json"
    if not meta_path.exists():
        return None
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    files = [folder / f for f in meta.get("files", [])]
    if not files or not all(f.exists() for f in files):
        return None
    return meta, [f.read_bytes() for f in files]


def _save_cache(folder: Path, meta: dict[str, Any], blobs: list[bytes]) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    for old in folder.glob("part-*"):
        old.unlink()
    names = []
    for i, blob in enumerate(blobs, start=1):
        name = f"part-{i:03d}{_ext(blob)}"
        (folder / name).write_bytes(blob)
        names.append(name)
    # Only identifiers go in the metadata: no token and no signed download URLs.
    (folder / "export.json").write_text(json.dumps({**meta, "files": names}, indent=2), encoding="utf-8")


def _frames_from_blobs(blobs: list[bytes]) -> pd.DataFrame:
    frames = [read_csv_bytes(payload) for blob in blobs for _name, payload in decode_download(blob)]
    frames = [f for f in frames if len(f.columns)]
    return pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()


def _cached_pull(folder: Path, report_type: str, start: str, end: str) -> ExportPull | None:
    cached = _load_cache(folder)
    if cached is None:
        return None
    meta, blobs = cached
    log.info("Using cached %s export %s (%s to %s)", report_type, meta.get("export_id"), start, end)
    return ExportPull(report_type, start, end, str(meta.get("export_id", "")), str(meta.get("created_at", "")),
                      "cache", _frames_from_blobs(blobs), len(blobs))


def fetch_exports(get_client: Callable[[], GitHubBillingClient], report_types: list[str], start: str, end: str,
                  cache_dir: Path, refresh: bool, timeout_s: float, max_days: int = 31,
                  clock: Callable[[], float] = time.monotonic) -> dict[str, list[ExportPull]]:
    """Every export for every report type and window, from the cache, a reusable export or a new export.

    GitHub runs one usage report export at a time per enterprise, so exports
    are requested, waited for and downloaded one after another. Each download
    is cached as soon as it lands, so a rerun resumes where a failed run
    stopped. poll_timeout_s bounds the wait for each export.
    """
    windows = export_windows(start, end, max_days)
    todo = [(rt, lo, hi) for rt in report_types for lo, hi in windows]
    done: dict[tuple[str, str, str], ExportPull] = {}
    for i, (rt, lo, hi) in enumerate(todo, start=1):
        folder = cache_folder(cache_dir, rt, lo, hi)
        cached = None if refresh else _cached_pull(folder, rt, lo, hi)
        if cached is not None:
            done[(rt, lo, hi)] = cached
            continue
        client = get_client()
        info = None if refresh else client.find_reusable(rt, lo, hi)
        origin = "reused export"
        if info is not None:
            log.info("[%d/%d] Reusing %s %s export %s (%s to %s)", i, len(todo), str(info.get("status", "")).lower(),
                     rt, export_id(info), lo, hi)
        else:
            origin = "new export"
            info = client.create_export_when_free(rt, lo, hi, timeout_s)
            log.info("[%d/%d] Requested %s export %s for %s to %s", i, len(todo), rt, export_id(info), lo, hi)
        ready = str(info.get("status", "")).lower() == COMPLETED_STATUS
        if not (ready and download_urls(info)):
            info = client.get_export(export_id(info)) if ready else client.wait_for_export(export_id(info), timeout_s)
        urls = download_urls(info)
        if not urls:
            raise GitHubApiError(f"{rt} export {export_id(info)} ({lo} to {hi}) completed with no download_urls")
        blobs = [client.download(u) for u in urls]
        meta = {"report_type": rt, "start_date": lo, "end_date": hi, "export_id": export_id(info),
                "created_at": str(info.get("created_at", "")), "status": str(info.get("status", "")),
                "downloaded_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}
        _save_cache(folder, meta, blobs)
        log.info("[%d/%d] Downloaded %d file(s) for %s export %s (%s to %s)", i, len(todo), len(blobs), rt,
                 meta["export_id"], lo, hi)
        done[(rt, lo, hi)] = ExportPull(rt, lo, hi, meta["export_id"], meta["created_at"], origin,
                                        _frames_from_blobs(blobs), len(blobs))
    return {rt: [done[(rt, lo, hi)] for lo, hi in windows] for rt in report_types}


# ---------------------------------------------------------------- normalization

def snake(name: Any) -> str:
    """snake_case a header or value: camelCase and spaces both become underscores."""
    return normalize_headers([name])[0]


def is_ai_sku(sku: pd.Series) -> pd.Series:
    """True for AI consumption SKUs: 'copilot_ai_credit', 'Copilot AI Credits', premium requests."""
    s = sku.fillna("").astype(str).map(snake)
    return s.str.contains("ai_credit", regex=False) | s.str.contains("premium_request", regex=False)


def parse_dates(values: pd.Series) -> tuple[pd.Series, pd.Series]:
    """Parse ISO dates, ISO timestamps (Z or offset) and M/D/YYYY to YYYY-MM-DD in UTC.

    Returns (parsed strings with NA where parsing failed, mask of non-blank values that failed).
    """
    s = values.astype("string").str.strip()
    s = s.mask(s == "", pd.NA)
    parsed = pd.to_datetime(s, format="ISO8601", utc=True, errors="coerce")
    for fmt in DATE_FALLBACK_FORMATS:
        todo = parsed.isna() & s.notna()
        if not todo.any():
            break
        parsed.loc[todo] = pd.to_datetime(s[todo], format=fmt, utc=True, errors="coerce")
    out = parsed.dt.strftime("%Y-%m-%d").astype("string")
    failed = parsed.isna() & s.notna()
    return out, failed


@dataclass
class NormalizedExport:
    report_type: str
    frame: pd.DataFrame
    unmapped: dict[str, int] = field(default_factory=dict)  # source column -> non-blank values
    filled_blank: list[str] = field(default_factory=list)
    date_failures: int = 0
    date_samples: list[str] = field(default_factory=list)
    numeric_coerced: dict[str, int] = field(default_factory=dict)


def _target(col: str, aliases: dict[str, str]) -> str | None:
    if col in SCHEMA_COLUMNS:
        return col
    if col in aliases:
        return aliases[col]
    if col.endswith("_tokens") and col[: -len("_tokens")] in TOKEN_COLUMNS:
        return col[: -len("_tokens")]
    return None


def normalize_export(raw: pd.DataFrame, report_type: str, aliases: dict[str, str]) -> NormalizedExport:
    """Map one export's columns onto the input schema, parse dates and cast numbers."""
    alias_map = {snake(k): snake(v) for k, v in (aliases or {}).items()}
    df = raw.copy()
    df.columns = normalize_headers(df.columns)
    out = pd.DataFrame(index=df.index)
    unmapped: dict[str, int] = {}
    for pos, col in enumerate(df.columns):
        values = df.iloc[:, pos].astype("string").str.strip()
        values = values.mask(values == "", pd.NA)
        tgt = _target(col, alias_map)
        if tgt is None or tgt not in SCHEMA_COLUMNS:
            unmapped[col] = unmapped.get(col, 0) + int(values.notna().sum())
            continue
        # Several source headers can map to one schema column (renamed between export versions): fill gaps in order.
        out[tgt] = values if tgt not in out else out[tgt].fillna(values)
    filled = [c for c in SCHEMA_COLUMNS if c not in out.columns]
    for c in filled:
        out[c] = pd.Series(pd.NA, index=out.index, dtype="string")
    out = out[SCHEMA_COLUMNS]
    if unmapped:
        log.warning("%s export: %d column(s) map to no input column and are not used: %s", report_type, len(unmapped),
                    ", ".join(sorted(unmapped)))
    if filled:
        log.warning("%s export: %d input column(s) missing, added blank: %s", report_type, len(filled), ", ".join(filled))

    dates, failed = parse_dates(out["date"])
    samples = sorted(set(out.loc[failed, "date"].astype(str)))[:5]
    if failed.any():
        log.warning("%s export: %d date value(s) could not be parsed, for example: %s", report_type, int(failed.sum()),
                    ", ".join(samples))
        dates = dates.fillna(out["date"])  # keep the raw text so the report counts these rows as invalid date
    out["date"] = dates

    coerced: dict[str, int] = {}
    for col in SCHEMA_NUMERIC:
        text = out[col].str.replace(r"[$,\s]", "", regex=True)
        num = pd.to_numeric(text, errors="coerce")
        bad = int((num.isna() & out[col].notna()).sum())
        if bad:
            coerced[col] = bad
            log.warning("%s export: %d non-numeric %s value(s) set to null", report_type, bad, col)
        out[col] = num
    return NormalizedExport(report_type, out, unmapped, filled, int(failed.sum()), samples, coerced)


# ---------------------------------------------------------------- combine and reconcile

def combine(exports: dict[str, NormalizedExport]) -> tuple[pd.DataFrame, pd.DataFrame]:
    """AI consumption rows from the ai_credit export, every other row from detailed. Returns (rows, rows by source)."""
    parts, rows = [], []
    det, ai = exports.get("detailed"), exports.get("ai_credit")
    if det is not None:
        det_ai = is_ai_sku(det.frame["sku"])
        keep = ~det_ai if ai is not None else pd.Series(True, index=det.frame.index)
        parts.append(det.frame[keep])
        rows.append({"report_type": "detailed", "rows_in_export": len(det.frame), "rows_used": int(keep.sum()),
                     "rows_not_used": int((~keep).sum()),
                     "note": "AI consumption rows not used; taken from the ai_credit export" if ai is not None
                     else "ai_credit not pulled; AI rows taken from detailed"})
    if ai is not None:
        sku = ai.frame["sku"]
        keep = is_ai_sku(sku) | sku.isna()
        parts.append(ai.frame[keep])
        rows.append({"report_type": "ai_credit", "rows_in_export": len(ai.frame), "rows_used": int(keep.sum()),
                     "rows_not_used": int((~keep).sum()),
                     "note": "non-AI SKU rows not used; taken from the detailed export" if (~keep).any() else ""})
        if (~keep).any():
            log.warning("ai_credit export: %d row(s) with a non-AI SKU not used", int((~keep).sum()))
    combined = pd.concat(parts, ignore_index=True) if parts else pd.DataFrame(columns=SCHEMA_COLUMNS)
    rows.append({"report_type": "combined input", "rows_in_export": None, "rows_used": len(combined),
                 "rows_not_used": None, "note": "written to input_data.csv"})
    return combined, pd.DataFrame(rows)


def reconcile_ai(det: pd.DataFrame, ai: pd.DataFrame, tolerance_usd: float) -> pd.DataFrame:
    """Monthly net_amount of AI consumption rows in the detailed export vs the ai_credit export."""
    def monthly(df: pd.DataFrame, mask: pd.Series) -> pd.Series:
        sub = df[mask]
        month = sub["date"].astype("string").str.slice(0, 7).fillna("(invalid date)")
        month = month.where(month.str.match(r"^\d{4}-\d{2}$"), "(invalid date)")
        return sub["net_amount"].fillna(0.0).groupby(month).sum()

    d = monthly(det, is_ai_sku(det["sku"]))
    a = monthly(ai, is_ai_sku(ai["sku"]) | ai["sku"].isna())
    months = sorted(set(d.index) | set(a.index))
    out = pd.DataFrame({"month": months,
                        "detailed_ai_net_amount": [float(d.get(m, 0.0)) for m in months],
                        "ai_credit_net_amount": [float(a.get(m, 0.0)) for m in months]})
    out["difference_usd"] = (out["ai_credit_net_amount"] - out["detailed_ai_net_amount"]).round(2) + 0.0
    out["within_tolerance"] = out["difference_usd"].abs() <= tolerance_usd
    for _, r in out[~out["within_tolerance"]].iterrows():
        log.warning("AI reconciliation %s: detailed $%.2f vs ai_credit $%.2f (difference $%.2f, tolerance $%.2f)",
                    r["month"], r["detailed_ai_net_amount"], r["ai_credit_net_amount"], r["difference_usd"],
                    tolerance_usd)
    return out


# ---------------------------------------------------------------- entry points

class ApiExportSource(CsvSource):
    """The combined API rows saved as input_data.csv, read exactly like a CSV export."""

    def __init__(self, path: str | Path, label: str) -> None:
        super().__init__(path)
        self.label = label

    def describe(self) -> str:
        return self.label


@dataclass
class ApiPull:
    frame: pd.DataFrame
    quality: dict[str, pd.DataFrame]
    label: str


def get_token(override: str | None = None) -> str:
    """The token to use: override (the script's GITHUB_TOKEN variable) when given, else the environment."""
    token = (override or "").strip()
    if token:
        log.warning("Using the token from the GITHUB_TOKEN variable in the script, not the environment. "
                    "Clear it after testing and never share or commit the script with it filled in.")
        return token
    token = os.environ.get("GITHUB_TOKEN", "").strip()
    if not token:
        near = [k for k in os.environ if "GITHUB" in k.upper() and k != "GITHUB_TOKEN"]
        hint = f" Found similar variable name(s): {', '.join(repr(k) for k in near)}." if near else ""
        raise GitHubAuthError("GITHUB_TOKEN is not set in this process." + hint + " PowerShell: "
                              "$env:GITHUB_TOKEN = \"...\"  cmd: set GITHUB_TOKEN=...  bash: export GITHUB_TOKEN=... "
                              "Set it in the same window you run the script from. "
                              + ROLE_MESSAGE)
    return token


def fetch_usage(cfg: dict[str, Any], enterprise: str | None, start: str, end: str, refresh: bool = False,
                cache_dir: str | Path | None = None, transport: Transport | None = None,
                sleep: Callable[[float], None] = time.sleep, clock: Callable[[], float] = time.monotonic,
                token: str | None = None) -> ApiPull:
    """Pull, normalize and combine the configured exports for start..end (inclusive).

    token overrides the GITHUB_TOKEN environment variable (for testing only).
    """
    api = cfg["api"]
    enterprise = enterprise or api.get("enterprise")
    if not enterprise:
        raise ValueError("--source api needs an enterprise: pass --enterprise or set api.enterprise in config")
    if start > end:
        raise ValueError(f"--start {start} is after --end {end}")
    folder = Path(cache_dir or api["cache_dir"])
    client: GitHubBillingClient | None = None
    http: Transport | None = transport

    def get_client() -> GitHubBillingClient:
        nonlocal client, http
        if client is None:
            if http is None:
                http = make_urllib_transport(api.get("ca_bundle"))
            client = GitHubBillingClient(api["base_url"], str(api["api_version"]), enterprise, get_token(token),
                                         transport=http, sleep=sleep, clock=clock)
        return client

    pulls = fetch_exports(get_client, list(api["report_types"]), start, end, folder, refresh,
                          float(api["poll_timeout_s"]), int(api["max_days_per_export"]), clock)

    def joined(ps: list[ExportPull]) -> pd.DataFrame:
        frames = [p.frame for p in ps if len(p.frame.columns)]
        return pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()

    norm = {rt: normalize_export(joined(ps), rt, api.get("aliases") or {}) for rt, ps in pulls.items()}
    combined, by_source = combine(norm)

    all_pulls = [p for ps in pulls.values() for p in ps]
    origins = pd.Series([p.origin for p in all_pulls]).value_counts()
    source_rows = [("Data source", "api"), ("API host", urllib.parse.urlsplit(api["base_url"]).netloc),
                   ("Enterprise", enterprise), ("Window", f"{start} to {end}"),
                   ("Report types", ", ".join(pulls)),
                   ("Exports", f"{len(all_pulls)} ({', '.join(f'{n} {o}' for o, n in origins.items())})")]
    quality: dict[str, pd.DataFrame] = {
        "dq_source": pd.DataFrame(source_rows, columns=["item", "value"]),
        "dq_source_exports": pd.DataFrame(
            [(p.report_type, p.start, p.end, p.export_id, p.created_at, p.origin, p.files, len(p.frame))
             for p in all_pulls],
            columns=["report_type", "start_date", "end_date", "export_id", "created_at", "loaded_from", "files",
                     "rows"]),
        "dq_rows_by_source": by_source,
        "dq_source_unmapped_columns": pd.DataFrame(
            [(rt, c, n) for rt, ne in norm.items() for c, n in sorted(ne.unmapped.items())],
            columns=["report_type", "source_column", "non_blank_values"]),
        "dq_source_columns_added_blank": pd.DataFrame(
            [(rt, c) for rt, ne in norm.items() for c in ne.filled_blank], columns=["report_type", "input_column"]),
        "dq_source_date_parse_failures": pd.DataFrame(
            [(rt, ne.date_failures, "; ".join(ne.date_samples)) for rt, ne in norm.items()],
            columns=["report_type", "rows", "sample_values"]),
    }
    if "detailed" in norm and "ai_credit" in norm:
        quality["dq_ai_reconciliation"] = reconcile_ai(norm["detailed"].frame, norm["ai_credit"].frame,
                                                       float(api["reconcile_tolerance_usd"]))
    label = f"GitHub API enterprise usage exports ({', '.join(pulls)}): {enterprise}, {start} to {end}"
    log.info("Combined %d rows from the API exports", len(combined))
    return ApiPull(combined, quality, label)


def csv_source_quality(source: CsvSource, rows: int) -> dict[str, pd.DataFrame]:
    """Data_Quality source tables for a plain CSV run."""
    return {
        "dq_source": pd.DataFrame([("Data source", "csv"), ("Input file", source.path.name)], columns=["item", "value"]),
        "dq_rows_by_source": pd.DataFrame([{"report_type": "csv", "rows_in_export": rows, "rows_used": rows,
                                            "rows_not_used": 0, "note": ""}]),
    }
