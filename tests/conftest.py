from pathlib import Path

import pytest

import beyond_path.main


@pytest.fixture(autouse=True)
def temp_database(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Every test app gets its own SQLite file instead of the real database."""
    db = tmp_path / "test.db"
    monkeypatch.setattr(beyond_path.main, "DB_FILE", db)
    return db
