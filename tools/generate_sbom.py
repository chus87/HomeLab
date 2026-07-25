#!/usr/bin/env python3
from __future__ import annotations

import argparse
import hashlib
import sys
import uuid
from pathlib import Path

sys.dont_write_bytecode = True

from supply_chain import docker_components, load_all_locks, write_json

ROOT = Path(__file__).resolve().parents[1]
VERSION = (ROOT / "VERSION").read_text(encoding="utf-8").strip()
PROJECT = "homelab-installer"
NAMESPACE = uuid.UUID("5e530f16-092b-5d2d-9adf-e69462b73a2b")
CREATED = "2026-01-01T00:00:00Z"


def bom_ref(kind: str, name: str, version: str) -> str:
    return f"urn:uuid:{uuid.uuid5(NAMESPACE, f'{kind}:{name}:{version}')}"


def spdx_id(kind: str, value: str) -> str:
    digest = hashlib.sha256(f"{kind}:{value}".encode()).hexdigest()[:20]
    return f"SPDXRef-{kind}-{digest}"


def python_inventory() -> list[dict[str, object]]:
    runtime, development = load_all_locks(ROOT)
    inventory: dict[str, dict[str, object]] = {}
    for scope, entries in (("runtime", runtime), ("development", development)):
        for item in entries:
            entry = inventory.setdefault(
                item.normalized_name,
                {
                    "name": item.normalized_name,
                    "version": item.version,
                    "purl": item.purl,
                    "hashes": set(),
                    "scopes": set(),
                },
            )
            if entry["version"] != item.version:
                raise ValueError(f"Versiones incompatibles para {item.normalized_name}")
            hashes = entry["hashes"]
            scopes = entry["scopes"]
            if not isinstance(hashes, set) or not isinstance(scopes, set):
                raise TypeError("Inventario interno inválido")
            hashes.update(item.hashes)
            scopes.add(scope)

    result: list[dict[str, object]] = []
    for name in sorted(inventory):
        entry = inventory[name]
        hashes = entry["hashes"]
        scopes = entry["scopes"]
        if not isinstance(hashes, set) or not isinstance(scopes, set):
            raise TypeError("Inventario interno inválido")
        result.append(
            {
                **entry,
                "hashes": sorted(hashes),
                "scopes": sorted(scopes),
            }
        )
    return result


def cyclonedx() -> dict[str, object]:
    project_ref = bom_ref("application", PROJECT, VERSION)
    components: list[dict[str, object]] = []
    component_refs: list[str] = []

    for item in python_inventory():
        reference = bom_ref("library", str(item["name"]), str(item["version"]))
        component_refs.append(reference)
        components.append(
            {
                "bom-ref": reference,
                "type": "library",
                "name": item["name"],
                "version": item["version"],
                "purl": item["purl"],
                "hashes": [
                    {"alg": "SHA-256", "content": value}
                    for value in item["hashes"]
                ],
                "properties": [
                    {
                        "name": "homelab:dependency-scope",
                        "value": ",".join(item["scopes"]),
                    }
                ],
            }
        )

    for item in docker_components(ROOT):
        reference = bom_ref("container", item["app"], item["reference"])
        component_refs.append(reference)
        components.append(
            {
                "bom-ref": reference,
                "type": "container",
                "name": item["reference"],
                "version": (
                    item["reference"].rsplit(":", 1)[-1]
                    if ":" in item["reference"]
                    else "unspecified"
                ),
                "purl": item["purl"],
                "properties": [
                    {"name": "homelab:module", "value": item["app"]}
                ],
            }
        )

    components.sort(key=lambda component: str(component["bom-ref"]))
    return {
        "$schema": "https://cyclonedx.org/schema/bom-1.6.schema.json",
        "bomFormat": "CycloneDX",
        "specVersion": "1.6",
        "serialNumber": (
            f"urn:uuid:{uuid.uuid5(NAMESPACE, f'cyclonedx:{PROJECT}:{VERSION}')}"
        ),
        "version": 1,
        "metadata": {
            "timestamp": CREATED,
            "component": {
                "bom-ref": project_ref,
                "type": "application",
                "name": PROJECT,
                "version": VERSION,
                "purl": f"pkg:github/chus87/HomeLab@{VERSION}",
            },
        },
        "components": components,
        "dependencies": [
            {"ref": project_ref, "dependsOn": sorted(component_refs)}
        ],
    }


def spdx() -> dict[str, object]:
    document_id = "SPDXRef-DOCUMENT"
    project_id = spdx_id("Application", f"{PROJECT}@{VERSION}")
    packages: list[dict[str, object]] = [
        {
            "SPDXID": project_id,
            "name": PROJECT,
            "versionInfo": VERSION,
            "downloadLocation": "NOASSERTION",
            "filesAnalyzed": False,
            "licenseConcluded": "NOASSERTION",
            "licenseDeclared": "NOASSERTION",
            "copyrightText": "NOASSERTION",
            "externalRefs": [
                {
                    "referenceCategory": "PACKAGE-MANAGER",
                    "referenceType": "purl",
                    "referenceLocator": f"pkg:github/chus87/HomeLab@{VERSION}",
                }
            ],
        }
    ]
    relationships: list[dict[str, str]] = [
        {
            "spdxElementId": document_id,
            "relationshipType": "DESCRIBES",
            "relatedSpdxElement": project_id,
        }
    ]

    for item in python_inventory():
        package_id = spdx_id("Python", f"{item['name']}@{item['version']}")
        packages.append(
            {
                "SPDXID": package_id,
                "name": item["name"],
                "versionInfo": item["version"],
                "downloadLocation": (
                    "https://pypi.org/project/"
                    + str(item["name"])
                    + "/"
                    + str(item["version"])
                    + "/"
                ),
                "filesAnalyzed": False,
                "licenseConcluded": "NOASSERTION",
                "licenseDeclared": "NOASSERTION",
                "copyrightText": "NOASSERTION",
                "checksums": [
                    {"algorithm": "SHA256", "checksumValue": value}
                    for value in item["hashes"]
                ],
                "externalRefs": [
                    {
                        "referenceCategory": "PACKAGE-MANAGER",
                        "referenceType": "purl",
                        "referenceLocator": item["purl"],
                    }
                ],
                "annotations": [
                    {
                        "annotationType": "OTHER",
                        "annotator": "Tool: homelab-generate-sbom",
                        "annotationDate": CREATED,
                        "comment": "dependency-scope=" + ",".join(item["scopes"]),
                    }
                ],
            }
        )
        relationships.append(
            {
                "spdxElementId": project_id,
                "relationshipType": "DEPENDS_ON",
                "relatedSpdxElement": package_id,
            }
        )

    for item in docker_components(ROOT):
        package_id = spdx_id("Container", f"{item['app']}:{item['reference']}")
        packages.append(
            {
                "SPDXID": package_id,
                "name": item["reference"],
                "versionInfo": "NOASSERTION",
                "downloadLocation": "NOASSERTION",
                "filesAnalyzed": False,
                "licenseConcluded": "NOASSERTION",
                "licenseDeclared": "NOASSERTION",
                "copyrightText": "NOASSERTION",
                "externalRefs": [
                    {
                        "referenceCategory": "PACKAGE-MANAGER",
                        "referenceType": "purl",
                        "referenceLocator": item["purl"],
                    }
                ],
                "annotations": [
                    {
                        "annotationType": "OTHER",
                        "annotator": "Tool: homelab-generate-sbom",
                        "annotationDate": CREATED,
                        "comment": "module=" + item["app"],
                    }
                ],
            }
        )
        relationships.append(
            {
                "spdxElementId": project_id,
                "relationshipType": "DEPENDS_ON",
                "relatedSpdxElement": package_id,
            }
        )

    packages.sort(key=lambda package: str(package["SPDXID"]))
    relationships.sort(
        key=lambda relation: (
            relation["spdxElementId"],
            relation["relationshipType"],
            relation["relatedSpdxElement"],
        )
    )
    return {
        "spdxVersion": "SPDX-2.3",
        "dataLicense": "CC0-1.0",
        "SPDXID": document_id,
        "name": f"{PROJECT}-{VERSION}",
        "documentNamespace": (
            f"https://github.com/chus87/HomeLab/releases/tag/v{VERSION}/spdx"
        ),
        "creationInfo": {
            "created": CREATED,
            "creators": ["Tool: homelab-generate-sbom"],
        },
        "packages": packages,
        "relationships": relationships,
    }


def write_sboms(output_dir: Path) -> tuple[Path, Path]:
    output_dir.mkdir(parents=True, exist_ok=True)
    cyclonedx_path = output_dir / "SBOM.cdx.json"
    spdx_path = output_dir / "SBOM.spdx.json"
    write_json(cyclonedx_path, cyclonedx())
    write_json(spdx_path, spdx())
    return cyclonedx_path, spdx_path


def main() -> int:
    parser = argparse.ArgumentParser(description="Genera SBOM deterministas")
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=ROOT / "dist",
        help="Directorio de salida (por defecto: dist)",
    )
    args = parser.parse_args()
    for path in write_sboms(args.output_dir.resolve()):
        print(path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
