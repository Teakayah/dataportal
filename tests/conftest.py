from __future__ import annotations

import os
from pathlib import Path
import pytest
from fastapi.testclient import TestClient

from src.db import reset_connections
from src.main import app


@pytest.fixture()
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    db_file = tmp_path / "test_portal.duckdb"
    monkeypatch.setenv("ENVIRONMENT", "development")
    monkeypatch.setenv("ENABLE_MOCK_AUTH", "true")
    monkeypatch.setenv("DEMO_DATA", "true")
    monkeypatch.setenv("USER_DATA_PATH", str(db_file))
    monkeypatch.setenv("DUCKDB_CATALOG_PATH", str(tmp_path / "nonexistent_dict.duckdb"))
    monkeypatch.setenv("DD_API_URL", "")
    reset_connections()
    with TestClient(app) as tc:
        yield tc
    reset_connections()
