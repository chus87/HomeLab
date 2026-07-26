from __future__ import annotations

from dataclasses import dataclass

import pytest

from homelab.errors import CommandError
from homelab.integrations.npm import NpmClient, ProxyHostRequest


@dataclass
class Response:
    payload: object
    text: str = ""

    def json(self) -> object:
        return self.payload


class FakeHttp:
    def __init__(self) -> None:
        self.responses: dict[tuple[str, str], Response] = {}
        self.calls: list[tuple[str, str, dict[str, object]]] = []
        self.closed = False

    def request(self, method: str, path: str, **kwargs: object) -> Response:
        self.calls.append((method, path, kwargs))
        return self.responses.get((method, path), Response({"id": 9}, "proxy-hosts"))

    def close(self) -> None:
        self.closed = True


def _client() -> tuple[NpmClient, FakeHttp]:
    client = object.__new__(NpmClient)
    http = FakeHttp()
    client.http = http  # type: ignore[assignment]
    client.token = ""
    return client, http


def test_authentication_headers_schema_and_close() -> None:
    client, http = _client()
    with pytest.raises(CommandError, match="no está autenticado"):
        client.headers()

    http.responses[("POST", "/tokens")] = Response({"token": "abc"})
    client.authenticate("user", "secret")
    assert client.headers() == {"Authorization": "Bearer abc"}
    assert http.calls[-1][2]["json_data"] == {"identity": "user", "secret": "secret"}

    http.responses[("GET", "/schema")] = Response({}, "contains proxy-hosts")
    client.check_schema()
    http.responses[("GET", "/schema")] = Response({}, "otra cosa")
    with pytest.raises(CommandError, match="no contiene proxy-hosts"):
        client.check_schema()

    client.close()
    assert http.closed


def test_authentication_rejects_missing_token() -> None:
    client, http = _client()
    http.responses[("POST", "/tokens")] = Response({})
    with pytest.raises(CommandError, match="no ha devuelto un token"):
        client.authenticate("user", "secret")


@pytest.mark.parametrize("identifier", ["bad", None, 0, -1])
def test_create_certificate_rejects_invalid_identifier(identifier: object) -> None:
    client, http = _client()
    client.token = "token"
    http.responses[("POST", "/nginx/certificates")] = Response({"id": identifier})
    with pytest.raises(CommandError):
        client.create_certificate("example.test", "a@example.test", "duck-token")


def test_create_certificate_sends_duckdns_payload_and_returns_id() -> None:
    client, http = _client()
    client.token = "token"
    http.responses[("POST", "/nginx/certificates")] = Response({"id": "42"})

    assert client.create_certificate("example.test", "a@example.test", "duck-token") == 42
    payload = http.calls[-1][2]["json_data"]
    assert payload["domain_names"] == ["example.test", "*.example.test"]
    assert payload["meta"]["dns_provider_credentials"] == "dns_duckdns_token=duck-token"


def test_mutations_delete_restore_and_recreate_use_stable_payloads() -> None:
    client, http = _client()
    client.token = "token"
    host = {
        "domain_names": ["demo.test"],
        "forward_scheme": "http",
        "forward_host": "demo",
        "forward_port": 8080,
        "enabled": True,
        "ignored": "must-not-be-sent",
    }
    http.responses[("PUT", "/nginx/proxy-hosts/7")] = Response({"id": 7})
    http.responses[("POST", "/nginx/proxy-hosts")] = Response({"id": 8})

    assert client.restore_proxy_host(7, host)["id"] == 7
    assert client.recreate_proxy_host(host)["id"] == 8
    client.delete_proxy_host(7)
    client.delete_certificate(3)

    restore_payload = http.calls[0][2]["json_data"]
    recreate_payload = http.calls[1][2]["json_data"]
    assert restore_payload == recreate_payload
    assert "ignored" not in restore_payload
    assert [(method, path) for method, path, _ in http.calls[-2:]] == [
        ("DELETE", "/nginx/proxy-hosts/7"),
        ("DELETE", "/nginx/certificates/3"),
    ]


def test_proxy_payload_without_certificate_disables_tls() -> None:
    payload = NpmClient.payload(ProxyHostRequest("demo.test", "demo", 80))
    assert payload["certificate_id"] == 0
    assert payload["ssl_forced"] is False
    assert payload["http2_support"] is False
