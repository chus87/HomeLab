from __future__ import annotations

import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import cast

from ..errors import CommandError
from ..types import JsonObject
from .dto import GitHubRelease, require_object, require_object_list
from .http import HttpClient


class GitHubReleaseClient:
    def __init__(self, cache_dir: Path, logger: object | None = None) -> None:
        self.cache_dir = cache_dir / "github"
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.logger = logger

    def _cached_release(self, cache: Path, max_age: int) -> GitHubRelease | None:
        if not cache.is_file():
            return None
        try:
            loaded: object = json.loads(cache.read_text(encoding="utf-8"))
            root = require_object(loaded, context="Caché de GitHub")
            stamp = datetime.fromisoformat(str(root["cached_at"]))
            if datetime.now(timezone.utc) - stamp > timedelta(seconds=max_age):
                return None
            release = require_object(root.get("release"), context="Release en caché de GitHub")
            return GitHubRelease.from_mapping(release)
        except (CommandError, KeyError, OSError, TypeError, ValueError):
            return None

    def latest_release(
        self,
        repository: str,
        *,
        include_prereleases: bool = False,
        max_age: int = 3600,
    ) -> GitHubRelease:
        safe = repository.replace("/", "__")
        cache = self.cache_dir / f"{safe}.json"
        cached = self._cached_release(cache, max_age)
        if cached is not None:
            return cached

        token_path = os.environ.get("HOMELAB_GITHUB_TOKEN_FILE", "")
        token_file = Path(token_path) if token_path else None
        headers = {
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        }
        if token_file and token_file.is_file():
            headers["Authorization"] = f"Bearer {token_file.read_text(encoding='utf-8').strip()}"

        client = HttpClient(base_url="https://api.github.com", timeout=30, logger=self.logger)
        try:
            if include_prereleases:
                releases = require_object_list(
                    client.get_json(f"/repos/{repository}/releases?per_page=20", headers=headers),
                    context="Releases de GitHub",
                )
                release_data = next((item for item in releases if not bool(item.get("draft"))), None)
            else:
                release_data = client.get_json_object(
                    f"/repos/{repository}/releases/latest",
                    headers=headers,
                )
        finally:
            client.close()
        if release_data is None:
            raise CommandError(f"GitHub no devolvió releases para {repository}")
        release = GitHubRelease.from_mapping(release_data)
        cache.write_text(
            json.dumps(
                {"cached_at": datetime.now(timezone.utc).isoformat(), "release": release.to_mapping()},
                ensure_ascii=False,
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )
        os.chmod(cache, 0o600)
        return release

    def latest(self, repository: str, **kwargs: object) -> JsonObject:
        """Adaptador compatible para consumidores que aún esperan un objeto JSON."""
        return cast(JsonObject, self.latest_release(repository, **kwargs).to_mapping())
