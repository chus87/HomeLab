from __future__ import annotations

import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from ..errors import CommandError
from .http import HttpClient


class GitHubReleaseClient:
    def __init__(self, cache_dir: Path, logger=None) -> None:
        self.cache_dir = cache_dir / "github"
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.logger = logger

    def latest(self, repository: str, *, include_prereleases: bool = False, max_age: int = 3600) -> dict[str, Any]:
        safe = repository.replace("/", "__")
        cache = self.cache_dir / f"{safe}.json"
        if cache.is_file():
            try:
                cached = json.loads(cache.read_text(encoding="utf-8"))
                stamp = datetime.fromisoformat(cached["cached_at"])
                if datetime.now(timezone.utc) - stamp <= timedelta(seconds=max_age):
                    return cached["release"]
            except Exception:
                pass
        token_file = Path(os.environ.get("HOMELAB_GITHUB_TOKEN_FILE", "")) if os.environ.get("HOMELAB_GITHUB_TOKEN_FILE") else None
        headers: dict[str, str] = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"}
        if token_file and token_file.is_file():
            headers["Authorization"] = f"Bearer {token_file.read_text(encoding='utf-8').strip()}"
        client = HttpClient(base_url="https://api.github.com", timeout=30, logger=self.logger)
        try:
            if include_prereleases:
                releases = client.get_json(f"/repos/{repository}/releases?per_page=20", headers=headers)
                release = next((item for item in releases if not item.get("draft")), None)
            else:
                release = client.get_json(f"/repos/{repository}/releases/latest", headers=headers)
        finally:
            client.close()
        if not release:
            raise CommandError(f"GitHub no devolvió releases para {repository}")
        cache.write_text(
            json.dumps({"cached_at": datetime.now(timezone.utc).isoformat(), "release": release}, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        os.chmod(cache, 0o600)
        return release
