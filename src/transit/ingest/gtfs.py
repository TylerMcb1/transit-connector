"""Static GTFS ingest: download, archive, and load a feed into the repo (M1).

Downloads are archived locally under `{DATA_DIR}/raw/gtfs/{agency}/{YYYY-MM-DD}.zip`. When the
`R2_*` settings are all set, each downloaded zip is also uploaded to the R2 bucket under
`gtfs/{agency}/{YYYY-MM-DD}.zip`. Every run rewrites `{DATA_DIR}/SOURCES.md`.

Usage:
    uv run python -m transit.ingest.gtfs --agency cta              # download (once per day) + load
    uv run python -m transit.ingest.gtfs --agency cta --zip FILE   # load a local zip
    uv run python -m transit.ingest.gtfs --agency cta --no-upload  # skip the R2 upload
"""

from __future__ import annotations

import argparse
import hashlib
import html
import re
import shutil
import sys
import tempfile
import time
import zipfile
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path, PurePosixPath
from urllib.parse import urljoin, urlparse
from zoneinfo import ZoneInfo

import httpx

from transit.ingest.feeds import FEEDS, ROUTE_TYPE_NAMES, StaticFeedSource
from transit.ingest.sources import write_sources
from transit.settings import get_env_settings
from transit.storage.archive import archive_from_env
from transit.storage.duckdb_repo import DuckDBRepo
from transit.storage.duckdb_schema import GTFS_TABLES
from transit.storage.repo import FeedMeta, RouteTypeSummary, ServiceCoverage, TransitRepo

CHICAGO = ZoneInfo("America/Chicago")
USER_AGENT = "transit-connector/0.1 (open-source transit analysis)"
KNOWN_FILES = {t.file for t in GTFS_TABLES}
REQUIRED_FILES = {t.file for t in GTFS_TABLES if t.required}
CALENDAR_FILES = {"calendar.txt", "calendar_dates.txt"}
HREF = re.compile(r"""href\s*=\s*["']([^"']+)["']""", re.IGNORECASE)


class GtfsFeedError(ValueError):
    """The zip is not a usable GTFS feed."""


@dataclass(frozen=True)
class IngestResult:
    meta: FeedMeta
    row_counts: dict[str, int]
    coverage: ServiceCoverage
    route_types: list[RouteTypeSummary]
    seconds: float


def chicago_today() -> date:
    return datetime.now(CHICAGO).date()


def archive_key(agency_key: str, feed_date: date) -> str:
    """Object key of a feed zip in the remote archive."""
    return f"gtfs/{agency_key}/{feed_date.isoformat()}.zip"


def archive_path(archive_dir: Path, agency_key: str, feed_date: date) -> Path:
    return archive_dir / agency_key / f"{feed_date.isoformat()}.zip"


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def resolve_zip_url(source: StaticFeedSource, http: httpx.Client) -> str:
    """The zip URL to download: `source.url`, or the matching link on that page.

    A resolved link must stay on the page's host, so an edited page cannot send us elsewhere.
    """
    if source.link_pattern is None:
        return source.url
    resp = http.get(source.url)
    resp.raise_for_status()
    pattern = re.compile(source.link_pattern, re.IGNORECASE)
    page_url = str(resp.url)
    for href in HREF.findall(resp.text):
        link = urljoin(page_url, html.unescape(href).strip())
        if not pattern.search(urlparse(link).path):
            continue
        if urlparse(link).hostname != urlparse(page_url).hostname:
            raise GtfsFeedError(f"{source.agency_key}: feed link {link} is off {page_url}'s host")
        return link
    raise GtfsFeedError(
        f"{source.agency_key}: no link matching {source.link_pattern!r} on {source.url}; "
        "the page may have changed (use --zip to load a file you downloaded)"
    )


def download_feed(
    source: StaticFeedSource,
    archive_dir: Path,
    feed_date: date,
    *,
    client: httpx.Client | None = None,
    force: bool = False,
) -> Path:
    """Download a feed to the archive. Reuses today's archived zip unless `force`."""
    dest = archive_path(archive_dir, source.agency_key, feed_date)
    if dest.exists() and not force:
        return dest
    if source.requires_key:
        raise NotImplementedError(f"{source.agency_key}: keyed feed downloads are not set up yet")

    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(".zip.part")
    own_client = client is None
    http = client or httpx.Client(
        timeout=httpx.Timeout(120.0, connect=15.0),
        follow_redirects=True,
        headers={"User-Agent": USER_AGENT},
        transport=httpx.HTTPTransport(retries=3),
    )
    try:
        url = resolve_zip_url(source, http)
        with http.stream("GET", url) as resp:
            resp.raise_for_status()
            with tmp.open("wb") as f:
                for chunk in resp.iter_bytes():
                    f.write(chunk)
    finally:
        if own_client:
            http.close()

    if not zipfile.is_zipfile(tmp):
        tmp.unlink()
        raise GtfsFeedError(f"{source.agency_key}: download from {url} is not a zip file")
    tmp.replace(dest)
    return dest


def extract_gtfs(zip_path: Path, dest_dir: Path) -> dict[str, Path]:
    """Extract the GTFS files we load. Matches by base name, so feeds nested in a folder work.

    Members are written to paths we build ourselves (never the archive's own paths).
    """
    found: dict[str, Path] = {}
    with zipfile.ZipFile(zip_path) as zf:
        for info in zf.infolist():
            name = PurePosixPath(info.filename.replace("\\", "/")).name
            if info.is_dir() or name not in KNOWN_FILES or name in found:
                continue
            out = dest_dir / name
            with zf.open(info) as src, out.open("wb") as dst:
                shutil.copyfileobj(src, dst)
            found[name] = out

    missing = REQUIRED_FILES - found.keys()
    if missing:
        raise GtfsFeedError(f"{zip_path.name}: missing required GTFS files {sorted(missing)}")
    if not CALENDAR_FILES & found.keys():
        raise GtfsFeedError(f"{zip_path.name}: needs calendar.txt or calendar_dates.txt")
    return found


def ingest_feed(
    repo: TransitRepo,
    agency_key: str,
    zip_path: Path,
    feed_date: date,
    source_url: str | None = None,
) -> IngestResult:
    """Load one feed zip into the repo, replacing that agency's previous feed."""
    started = time.perf_counter()
    meta = FeedMeta(
        agency_key=agency_key,
        feed_date=feed_date,
        sha256=sha256_file(zip_path),
        size_bytes=zip_path.stat().st_size,
        source_url=source_url,
        archive_path=str(zip_path),
    )
    with tempfile.TemporaryDirectory(prefix=f"gtfs-{agency_key}-") as tmp:
        files = extract_gtfs(zip_path, Path(tmp))
        repo.load_gtfs_feed(meta, files)
    return IngestResult(
        meta=meta,
        row_counts=repo.gtfs_row_counts(agency_key),
        coverage=repo.service_coverage(agency_key),
        route_types=repo.route_type_summary(agency_key),
        seconds=time.perf_counter() - started,
    )


def format_summary(result: IngestResult) -> str:
    m = result.meta
    lines = [
        f"{m.agency_key}: loaded {m.archive_path} ({m.size_bytes / 1e6:.1f} MB, "
        f"sha256 {m.sha256[:12]}…) in {result.seconds:.1f}s",
        f"  service dates: {result.coverage.start} → {result.coverage.end}",
        "  rows:",
        *(f"    {table:<22}{n:>12,}" for table, n in result.row_counts.items()),
        "  routes by type:",
        *(
            f"    {ROUTE_TYPE_NAMES.get(rt.route_type, str(rt.route_type)):<22}"
            f"{rt.routes:>5} routes {rt.trips:>9,} trips"
            for rt in result.route_types
        ),
    ]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Download and load a static GTFS feed.")
    parser.add_argument("--agency", required=True, choices=sorted(FEEDS))
    parser.add_argument("--zip", type=Path, help="load this local zip instead of downloading")
    parser.add_argument("--force-download", action="store_true", help="re-download today's feed")
    parser.add_argument("--no-upload", action="store_true", help="do not upload to R2")
    parser.add_argument("--db", type=Path, help="DuckDB file (default: DUCKDB_PATH)")
    args = parser.parse_args(argv)

    env = get_env_settings()
    source = FEEDS[args.agency]
    feed_date = chicago_today()
    if args.zip:
        zip_path, url = args.zip, None
    else:
        archive_dir = env.data_dir / "raw" / "gtfs"
        zip_path = download_feed(source, archive_dir, feed_date, force=args.force_download)
        url = source.url

    with DuckDBRepo(args.db or env.duckdb_path) as repo:
        result = ingest_feed(repo, source.agency_key, zip_path, feed_date, source_url=url)
        sources_path = write_sources(repo, FEEDS, env.data_dir / "SOURCES.md")
    print(format_summary(result))

    archive = None if args.no_upload or args.zip else archive_from_env(env)
    if archive:
        key = archive_key(source.agency_key, feed_date)
        archive.upload(zip_path, key)
        print(f"  archived to R2: {archive.bucket}/{key}")
    else:
        print("  archive: local only (R2 upload skipped or not configured)")
    print(f"  sources: {sources_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
