from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import cast

import httpx

from ..errors import CommandError
from ..logging import LoggerPort
from ..types import JsonObject, JsonValue
from .dto import NpmCertificate, NpmDnsProvider, NpmProxyHost, require_object
from .http import HttpClient


@dataclass(frozen=True, slots=True)
class ProxyHostRequest:
    domain: str
    forward_host: str
    forward_port: int
    scheme: str = "http"
    websocket: bool = False
    access: str = "public"
    advanced: str = ""
    certificate_id: int = 0


class NpmClient:
    def __init__(self, base_url: str = "http://127.0.0.1:81/api", logger: LoggerPort | None = None) -> None:
        self.http = HttpClient(base_url=base_url, timeout=240, logger=logger)
        self.token = ""

    def close(self) -> None:
        self.http.close()

    def authenticate(self, identity: str, secret: str) -> None:
        response = self.http.request(
            "POST",
            "/tokens",
            json_data={"identity": identity, "secret": secret},
            expected=(200, 201),
            retries=0,
        )
        token_payload = require_object(response.json(), context="Token de NPM")
        token = str(token_payload.get("token", ""))
        if not token:
            raise CommandError("Nginx Proxy Manager no ha devuelto un token")
        self.token = token

    def headers(self) -> dict[str, str]:
        if not self.token:
            raise CommandError("Nginx Proxy Manager no está autenticado")
        return {"Authorization": f"Bearer {self.token}"}

    def check_schema(self) -> None:
        response = self.http.request("GET", "/schema", expected=(200,), retries=0)
        if "proxy-hosts" not in response.text:
            raise CommandError("La API de NPM no contiene proxy-hosts")

    def proxy_hosts(self) -> tuple[NpmProxyHost, ...]:
        return tuple(
            NpmProxyHost.from_mapping(item)
            for item in self.http.get_json_objects(
                "/nginx/proxy-hosts?expand=owner,access_list,certificate",
                headers=self.headers(),
            )
        )

    def certificates(self) -> tuple[NpmCertificate, ...]:
        return tuple(
            NpmCertificate.from_mapping(item)
            for item in self.http.get_json_objects(
                "/nginx/certificates?expand=owner",
                headers=self.headers(),
            )
        )

    def providers(self) -> tuple[NpmDnsProvider, ...]:
        return tuple(
            NpmDnsProvider.from_mapping(item)
            for item in self.http.get_json_objects(
                "/nginx/certificates/dns-providers",
                headers=self.headers(),
            )
        )

    def list_proxy_hosts(self) -> list[JsonObject]:
        return [item.to_mapping() for item in self.proxy_hosts()]

    def list_certificates(self) -> list[JsonObject]:
        return [
            {
                "id": item.certificate_id,
                "domain_names": list(item.domain_names),
                "provider": item.provider,
            }
            for item in self.certificates()
        ]

    def dns_providers(self) -> list[JsonObject]:
        return [{"id": item.provider_id, "name": item.name} for item in self.providers()]

    def create_certificate(self, base_domain: str, email: str, token: str) -> int:
        payload: JsonObject = {
            "provider": "letsencrypt",
            "nice_name": f"Homelab DuckDNS - {base_domain}",
            "domain_names": [base_domain, f"*.{base_domain}"],
            "meta": {
                "letsencrypt_email": email,
                "letsencrypt_agree": True,
                "dns_challenge": True,
                "dns_provider": "duckdns",
                "dns_provider_credentials": f"dns_duckdns_token={token}",
                "propagation_seconds": 120,
            },
        }
        response = self.http.request(
            "POST",
            "/nginx/certificates",
            headers=self.headers(),
            json_data=payload,
            expected=(200, 201),
        )
        result = require_object(response.json(), context="Certificado creado por NPM")
        try:
            certificate_id = int(cast(int | str, result.get("id", 0)))
        except (TypeError, ValueError) as exc:
            raise CommandError("NPM devolvió un identificador de certificado inválido") from exc
        if certificate_id <= 0:
            raise CommandError("NPM no ha creado el certificado")
        return certificate_id

    @staticmethod
    def payload(request: ProxyHostRequest) -> JsonObject:
        ssl = request.certificate_id > 0
        return {
            "domain_names": [request.domain],
            "forward_scheme": request.scheme,
            "forward_host": request.forward_host,
            "forward_port": request.forward_port,
            "access_list_id": 0,
            "certificate_id": request.certificate_id,
            "ssl_forced": ssl,
            "caching_enabled": False,
            "block_exploits": True,
            "advanced_config": request.advanced,
            "meta": {"letsencrypt_agree": False, "dns_challenge": False},
            "allow_websocket_upgrade": request.websocket,
            "http2_support": ssl,
            "hsts_enabled": ssl,
            "hsts_subdomains": False,
            "enabled": True,
            "locations": [],
        }

    def _mutation_response(self, response: httpx.Response, *, context: str) -> JsonObject:
        payload = response.json()
        return require_object(payload, context=context)

    def create_proxy_host(self, request: ProxyHostRequest) -> JsonObject:
        response = self.http.request(
            "POST",
            "/nginx/proxy-hosts",
            headers=self.headers(),
            json_data=self.payload(request),
            expected=(200, 201),
        )
        return self._mutation_response(response, context="Proxy Host creado por NPM")

    def update_proxy_host(self, remote_id: int, request: ProxyHostRequest) -> JsonObject:
        response = self.http.request(
            "PUT",
            f"/nginx/proxy-hosts/{remote_id}",
            headers=self.headers(),
            json_data=self.payload(request),
            expected=(200, 201),
        )
        return self._mutation_response(response, context="Proxy Host actualizado por NPM")

    def delete_proxy_host(self, remote_id: int) -> None:
        self.http.request(
            "DELETE",
            f"/nginx/proxy-hosts/{remote_id}",
            headers=self.headers(),
            expected=(200, 204),
        )

    def delete_certificate(self, certificate_id: int) -> None:
        self.http.request(
            "DELETE",
            f"/nginx/certificates/{certificate_id}",
            headers=self.headers(),
            expected=(200, 204),
        )

    @staticmethod
    def payload_from_host(item: Mapping[str, JsonValue]) -> JsonObject:
        domains = item.get("domain_names", [])
        if not isinstance(domains, list) or not domains:
            raise CommandError("Proxy Host de NPM sin dominio")
        mutable = (
            "domain_names",
            "forward_scheme",
            "forward_host",
            "forward_port",
            "access_list_id",
            "certificate_id",
            "ssl_forced",
            "caching_enabled",
            "block_exploits",
            "advanced_config",
            "meta",
            "allow_websocket_upgrade",
            "http2_support",
            "hsts_enabled",
            "hsts_subdomains",
            "enabled",
            "locations",
        )
        payload: JsonObject = {key: item[key] for key in mutable if key in item}
        payload["domain_names"] = [str(domain) for domain in domains]
        return payload

    def restore_proxy_host(self, remote_id: int, item: Mapping[str, JsonValue]) -> JsonObject:
        response = self.http.request(
            "PUT",
            f"/nginx/proxy-hosts/{remote_id}",
            headers=self.headers(),
            json_data=self.payload_from_host(item),
            expected=(200, 201),
        )
        return self._mutation_response(response, context="Proxy Host restaurado por NPM")

    def recreate_proxy_host(self, item: Mapping[str, JsonValue]) -> JsonObject:
        response = self.http.request(
            "POST",
            "/nginx/proxy-hosts",
            headers=self.headers(),
            json_data=self.payload_from_host(item),
            expected=(200, 201),
        )
        return self._mutation_response(response, context="Proxy Host recreado por NPM")
