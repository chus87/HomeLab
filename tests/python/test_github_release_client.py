from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from homelab.errors import CommandError
from homelab.integrations.github import GitHubReleaseClient


class FakeHttpClient:
    instances: list["FakeHttpClient"] = []
    payload: object = {}

    def __init__(self, *, base_url: str, timeout: int, logger: object | None = None) -> None:
        self.base_url = base_url
        self.timeout = timeout
        self.logger = logger
        self.calls: list[tuple[str, dict[str, str]]] = []
        self.closed = False
        type(self).instances.append(self)

    def get_json(self, path: str, *, headers: dict[str, str]) -> object:
        self.calls.append((path, headers))
        return type(self).payload

    def get_json_object(self, path: str, *, headers: dict[str, str]) -> dict[str, object]:
        self.calls.append((path, headers))
        assert isinstance(type(self).payload, dict)
        return type(self).payload

    def close(self) -> None:
        self.closed = True


def _release(tag: str, *, draft: bool = False, prerelease: bool = False) -> dict[str, object]:
    return {
        "tag_name": tag,
        "name": tag,
        "draft": draft,
        "prerelease": prerelease,
        "html_url": f"https://example.test/{tag}",
        "published_at": "2026-01-01T00:00:00Z",
    }


def test_valid_cache_avoids_network_and_returns_typed_release(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cache = tmp_path / "github" / "owner__repo.json"
    cache.parent.mkdir()
    cache.write_text(
        json.dumps(
            {
                "cached_at": datetime.now(timezone.utc).isoformat(),
                "release": _release("v1.2.3"),
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr("homelab.integrations.github.HttpClient", lambda **_kwargs: pytest.fail("no debe usar red"))

    result = GitHubReleaseClient(tmp_path).latest_release("owner/repo")

    assert result.tag_name == "v1.2.3"


def test_invalid_and_expired_cache_are_ignored(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("homelab.integrations.github.HttpClient", FakeHttpClient)
    client = GitHubReleaseClient(tmp_path)
    cache = tmp_path / "github" / "owner__repo.json"
    cache.write_text("{", encoding="utf-8")
    FakeHttpClient.payload = _release("v2")
    assert client.latest_release("owner/repo").tag_name == "v2"

    cache.write_text(
        json.dumps(
            {
                "cached_at": (datetime.now(timezone.utc) - timedelta(hours=2)).isoformat(),
                "release": _release("old"),
            }
        ),
        encoding="utf-8",
    )
    FakeHttpClient.payload = _release("v3")
    assert client.latest_release("owner/repo", max_age=60).tag_name == "v3"
    assert all(instance.closed for instance in FakeHttpClient.instances)


def test_latest_release_uses_token_and_writes_private_cache(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    token = tmp_path / "token"
    token.write_text("secret-token\n", encoding="utf-8")
    monkeypatch.setenv("HOMELAB_GITHUB_TOKEN_FILE", str(token))
    monkeypatch.setattr("homelab.integrations.github.HttpClient", FakeHttpClient)
    FakeHttpClient.instances.clear()
    FakeHttpClient.payload = _release("v4")

    result = GitHubReleaseClient(tmp_path).latest_release("owner/repo")

    instance = FakeHttpClient.instances[-1]
    assert result.tag_name == "v4"
    assert instance.calls == [
        (
            "/repos/owner/repo/releases/latest",
            {
                "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": "2022-11-28",
                "Authorization": "Bearer secret-token",
            },
        )
    ]
    cache = tmp_path / "github" / "owner__repo.json"
    assert cache.is_file()
    assert oct(cache.stat().st_mode & 0o777) == "0o600"


def test_prerelease_mode_skips_drafts_and_uses_first_publishable_release(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("homelab.integrations.github.HttpClient", FakeHttpClient)
    FakeHttpClient.instances.clear()
    FakeHttpClient.payload = [
        _release("draft", draft=True),
        _release("v5-rc1", prerelease=True),
        _release("v4"),
    ]

    result = GitHubReleaseClient(tmp_path).latest_release("owner/repo", include_prereleases=True)

    assert result.tag_name == "v5-rc1"
    assert FakeHttpClient.instances[-1].calls[0][0].endswith("?per_page=20")


def test_prerelease_mode_rejects_empty_or_draft_only_responses(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("homelab.integrations.github.HttpClient", FakeHttpClient)
    FakeHttpClient.payload = [_release("draft", draft=True)]

    with pytest.raises(CommandError, match="no devolvió releases"):
        GitHubReleaseClient(tmp_path).latest_release("owner/repo", include_prereleases=True)


def test_compatibility_adapter_returns_a_defensive_json_mapping(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("homelab.integrations.github.HttpClient", FakeHttpClient)
    FakeHttpClient.payload = _release("v6")

    result = GitHubReleaseClient(tmp_path).latest("owner/repo")

    assert result["tag_name"] == "v6"
    assert result["draft"] is False
