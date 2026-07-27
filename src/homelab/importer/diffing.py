from __future__ import annotations

import json
from dataclasses import dataclass
from enum import StrEnum

from ..types import JsonObject, JsonValue


class ChangeRisk(StrEnum):
    NORMAL = "normal"
    SECURITY = "security"
    STORAGE = "storage"
    NETWORK = "network"


@dataclass(frozen=True, slots=True)
class ImportChange:
    path: str
    before: JsonValue
    after: JsonValue
    risk: ChangeRisk

    def to_mapping(self) -> JsonObject:
        return {"path": self.path, "before": self.before, "after": self.after, "risk": self.risk.value}


def _risk(path: str) -> ChangeRisk:
    lowered = path.lower()
    if any(word in lowered for word in ("privileged", "security_opt", "cap_add", "devices", "socket", "pid", "ipc")):
        return ChangeRisk.SECURITY
    if any(word in lowered for word in ("volumes", "storage", "mount")):
        return ChangeRisk.STORAGE
    if any(word in lowered for word in ("ports", "network", "dns", "extra_hosts")):
        return ChangeRisk.NETWORK
    return ChangeRisk.NORMAL


def diff_mappings(before: JsonValue, after: JsonValue, *, path: str = "$") -> tuple[ImportChange, ...]:
    changes: list[ImportChange] = []
    if isinstance(before, dict) and isinstance(after, dict):
        for key in sorted(set(before) | set(after)):
            child = f"{path}.{key}"
            if key not in before:
                changes.append(ImportChange(child, None, after[key], _risk(child)))
            elif key not in after:
                changes.append(ImportChange(child, before[key], None, _risk(child)))
            else:
                changes.extend(diff_mappings(before[key], after[key], path=child))
        return tuple(changes)
    if isinstance(before, list) and isinstance(after, list):
        if json.dumps(before, sort_keys=True) != json.dumps(after, sort_keys=True):
            changes.append(ImportChange(path, before, after, _risk(path)))
        return tuple(changes)
    if before != after:
        changes.append(ImportChange(path, before, after, _risk(path)))
    return tuple(changes)
