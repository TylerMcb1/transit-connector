"""Remote archive for downloaded feed zips (Cloudflare R2, S3-compatible).

Archiving is optional: with no R2 settings the pipeline keeps the local copy only.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import boto3

from transit.settings import EnvSettings


class R2Archive:
    """Uploads files to one R2 bucket. `client` is any boto3 S3 client (tests pass a fake)."""

    def __init__(self, client: Any, bucket: str) -> None:
        self.client = client
        self.bucket = bucket

    def upload(self, local_path: Path, key: str) -> None:
        """Copy a local file to `key`. Re-uploading the same key replaces it."""
        self.client.upload_file(str(local_path), self.bucket, key)


def archive_from_env(env: EnvSettings) -> R2Archive | None:
    """An R2 archive if every R2 setting is present, otherwise None (local-only mode)."""
    if not (
        env.r2_account_id and env.r2_access_key_id and env.r2_secret_access_key and env.r2_bucket
    ):
        return None
    client = boto3.client(
        "s3",
        endpoint_url=f"https://{env.r2_account_id}.r2.cloudflarestorage.com",
        aws_access_key_id=env.r2_access_key_id.get_secret_value(),
        aws_secret_access_key=env.r2_secret_access_key.get_secret_value(),
        region_name="auto",
    )
    return R2Archive(client, env.r2_bucket)
