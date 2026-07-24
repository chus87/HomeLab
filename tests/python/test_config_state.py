from __future__ import annotations

import json
from pathlib import Path

from homelab.config import CONFIG_SCHEMA_VERSION, ConfigStore
from homelab.db import StateStore


def test_config_migrates_v3_and_preserves_backup(tmp_path: Path) -> None:
    config = tmp_path / "config.json"
    config.write_text(json.dumps({"schema_version": 3, "user": "tester", "local_root": str(tmp_path / "dockers")}), encoding="utf-8")
    store = ConfigStore(config, "tester", tmp_path)
    data = store.load()
    assert data["schema_version"] == CONFIG_SCHEMA_VERSION
    assert data["migration"]["imported_from"] == 3
    assert config.with_name("config.json.before-v4").exists()


def test_state_imports_legacy_and_marks_running_failed(tmp_path: Path) -> None:
    legacy = tmp_path / "state.json"
    legacy.write_text(json.dumps({"installed": {"immich": {"version": "3.0.3", "enabled": True, "storage_paths": {"library": "/data"}}}}), encoding="utf-8")
    with StateStore(tmp_path / "state.db", legacy) as state:
        app = state.application("immich")
        assert app and app["version"] == "3.0.3"
        operation = state.begin_operation("apply")
        assert operation
        state.db.execute("UPDATE operations SET owner_pid=? WHERE operation_id=?", (99999999, operation))
        state.db.commit()
    with StateStore(tmp_path / "state.db", legacy) as state:
        row = state.db.execute("SELECT status FROM operations WHERE operation_id=?", (operation,)).fetchone()
        assert row and row[0] == "failed"
        assert legacy.with_name("state.json.v31-backup").exists()
