"""R2 archive upload and generated data/SOURCES.md (no network, no real credentials)."""

from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Any

import pytest
from pydantic import SecretStr

from transit.ingest import gtfs
from transit.ingest.feeds import FEEDS
from transit.ingest.gtfs import archive_key, ingest_feed
from transit.ingest.sources import render_sources, write_sources
from transit.settings import EnvSettings, get_env_settings
from transit.storage.archive import R2Archive, archive_from_env
from transit.storage.duckdb_repo import DuckDBRepo
from transit.storage.repo import FeedMeta

from .test_gtfs_ingest import FEED_DATE, make_zip


class FakeS3:
    def __init__(self) -> None:
        self.uploads: list[tuple[str, str, str]] = []

    def upload_file(self, Filename: str, Bucket: str, Key: str) -> None:
        self.uploads.append((Filename, Bucket, Key))


def env(**overrides: Any) -> EnvSettings:
    base: dict[str, Any] = {
        "r2_account_id": "acct",
        "r2_access_key_id": SecretStr("id"),
        "r2_secret_access_key": SecretStr("secret"),
        "r2_bucket": "transit",
    }
    return EnvSettings(_env_file=None, **{**base, **overrides})


def test_archive_key_layout() -> None:
    assert archive_key("cta", date(2026, 12, 14)) == "gtfs/cta/2026-12-14.zip"


def test_r2_archive_uploads_to_bucket_and_key(tmp_path: Path) -> None:
    fake = FakeS3()
    f = tmp_path / "a.zip"
    f.write_bytes(b"zip")
    R2Archive(fake, "transit").upload(f, "gtfs/cta/2026-12-14.zip")
    assert fake.uploads == [(str(f), "transit", "gtfs/cta/2026-12-14.zip")]


@pytest.mark.parametrize(
    "missing", ["r2_account_id", "r2_access_key_id", "r2_secret_access_key", "r2_bucket"]
)
def test_no_archive_unless_every_r2_setting_is_set(missing: str) -> None:
    assert archive_from_env(env(**{missing: None})) is None


def test_archive_built_from_complete_settings() -> None:
    archive = archive_from_env(env())
    assert archive is not None
    assert archive.bucket == "transit"
    assert archive.client.meta.endpoint_url == "https://acct.r2.cloudflarestorage.com"


def test_render_sources_lists_every_loaded_feed() -> None:
    feeds = [
        FeedMeta("pace", date(2026, 12, 16), "b" * 64, 10, "https://example.test/p"),
        FeedMeta("cta", date(2026, 12, 15), "a" * 64, 10, None),
    ]
    md = render_sources(feeds, FEEDS)
    lines = md.splitlines()
    assert lines[-2].startswith("| CTA static GTFS |")  # sorted by agency
    assert lines[-1].startswith("| PACE static GTFS |")
    assert "2026-12-15" in lines[-2] and "`aaaaaaaaaaaa…`" in lines[-2]
    assert FEEDS["cta"].url in lines[-2]  # falls back to the configured URL
    assert "https://example.test/p" in lines[-1]
    assert "license_terms.txt" in lines[-1]


def test_write_sources_reads_the_repo(tmp_path: Path) -> None:
    zip_path = make_zip(tmp_path / "feed.zip")
    with DuckDBRepo(":memory:") as repo:
        ingest_feed(repo, "cta", zip_path, FEED_DATE, source_url=FEEDS["cta"].url)
        out = write_sources(repo, FEEDS, tmp_path / "out" / "SOURCES.md")
    text = out.read_text(encoding="utf-8")
    assert text.startswith("# Data sources")
    assert "| CTA static GTFS |" in text and "2026-12-14" in text


def _cli_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))
    get_env_settings.cache_clear()


def test_cli_uploads_downloaded_zip_and_writes_sources(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _cli_env(tmp_path, monkeypatch)
    fake = FakeS3()
    zip_path = make_zip(tmp_path / "dl.zip")
    monkeypatch.setattr(gtfs, "download_feed", lambda *a, **k: zip_path)
    monkeypatch.setattr(gtfs, "archive_from_env", lambda _env: R2Archive(fake, "transit"))
    assert gtfs.main(["--agency", "cta", "--db", str(tmp_path / "t.duckdb")]) == 0
    assert [(u[1], u[2][:9]) for u in fake.uploads] == [("transit", "gtfs/cta/")]
    assert "archived to R2: transit/gtfs/cta/" in capsys.readouterr().out
    assert (tmp_path / "data" / "SOURCES.md").exists()


def test_cli_no_upload_flag_and_local_zip_skip_r2(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _cli_env(tmp_path, monkeypatch)
    fake = FakeS3()
    zip_path = make_zip(tmp_path / "dl.zip")
    monkeypatch.setattr(gtfs, "download_feed", lambda *a, **k: zip_path)
    monkeypatch.setattr(gtfs, "archive_from_env", lambda _env: R2Archive(fake, "transit"))
    db = str(tmp_path / "t.duckdb")
    assert gtfs.main(["--agency", "cta", "--no-upload", "--db", db]) == 0
    assert gtfs.main(["--agency", "cta", "--zip", str(zip_path), "--db", db]) == 0
    assert fake.uploads == []
    assert "local only" in capsys.readouterr().out
