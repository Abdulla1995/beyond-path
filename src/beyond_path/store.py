"""SQLite storage for profiles (see D6).

One connection per operation keeps it safe under FastAPI's thread pool.
"""

import json
import sqlite3
import uuid
from collections.abc import Iterator
from contextlib import closing, contextmanager
from datetime import UTC, datetime
from pathlib import Path

from beyond_path.advisor import GoalSuggestion
from beyond_path.models import GapReport, LearningPath, Profile, ProfileIn, ProfileSkill

SCHEMA = """
CREATE TABLE IF NOT EXISTS profiles (
    id           TEXT PRIMARY KEY,
    name         TEXT NOT NULL DEFAULT '',
    total_years  REAL NOT NULL DEFAULT 0,
    experience   TEXT NOT NULL DEFAULT '',
    goal         TEXT NOT NULL DEFAULT '',
    added        TEXT NOT NULL DEFAULT '[]',
    removed      TEXT NOT NULL DEFAULT '[]',
    last_report  TEXT,
    last_path    TEXT,
    ai_suggestion TEXT,
    ai_key       TEXT,
    created_at   TEXT NOT NULL,
    updated_at   TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS profile_skills (
    profile_id  TEXT NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
    position    INTEGER NOT NULL,
    skill_id    INTEGER,
    name        TEXT NOT NULL,
    level       TEXT NOT NULL,
    years       REAL NOT NULL,
    PRIMARY KEY (profile_id, position)
);
"""


class ProfileStore:
    def __init__(self, path: Path) -> None:
        self._path = path
        with self._connect() as conn:
            conn.executescript(SCHEMA)
            # Databases created before D7 lack the path column.
            columns = {row["name"] for row in conn.execute("PRAGMA table_info(profiles)")}
            for column in ("last_path", "ai_suggestion", "ai_key"):
                if column not in columns:
                    conn.execute(f"ALTER TABLE profiles ADD COLUMN {column} TEXT")

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        with closing(sqlite3.connect(self._path)) as conn:
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA foreign_keys = ON")
            with conn:  # commits on success, rolls back on error
                yield conn

    def create(self, data: ProfileIn) -> Profile:
        profile_id = uuid.uuid4().hex
        now = _now()
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO profiles (id, created_at, updated_at) VALUES (?, ?, ?)",
                (profile_id, now, now),
            )
            self._write(conn, profile_id, data, now)
        return self.get(profile_id)

    def update(self, profile_id: str, data: ProfileIn) -> Profile | None:
        with self._connect() as conn:
            if not conn.execute("SELECT 1 FROM profiles WHERE id = ?", (profile_id,)).fetchone():
                return None
            self._write(conn, profile_id, data, _now())
        return self.get(profile_id)

    def save_report(self, profile_id: str, report: GapReport) -> None:
        with self._connect() as conn:
            conn.execute(
                "UPDATE profiles SET last_report = ?, updated_at = ? WHERE id = ?",
                (report.model_dump_json(), _now(), profile_id),
            )

    def get_ai(self, profile_id: str) -> tuple[GoalSuggestion | None, str | None]:
        """The saved AI suggestion and the key it was made for (D5)."""
        with self._connect() as conn:
            row = conn.execute(
                "SELECT ai_suggestion, ai_key FROM profiles WHERE id = ?", (profile_id,)
            ).fetchone()
        if row is None or row["ai_suggestion"] is None:
            return None, None
        return GoalSuggestion.model_validate_json(row["ai_suggestion"]), row["ai_key"]

    def save_ai(self, profile_id: str, suggestion: GoalSuggestion, key: str) -> None:
        with self._connect() as conn:
            conn.execute(
                "UPDATE profiles SET ai_suggestion = ?, ai_key = ? WHERE id = ?",
                (suggestion.model_dump_json(), key, profile_id),
            )

    def save_path(self, profile_id: str, path: LearningPath) -> None:
        with self._connect() as conn:
            conn.execute(
                "UPDATE profiles SET last_path = ?, updated_at = ? WHERE id = ?",
                (path.model_dump_json(), _now(), profile_id),
            )

    def get(self, profile_id: str) -> Profile | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM profiles WHERE id = ?", (profile_id,)).fetchone()
            if row is None:
                return None
            skills = conn.execute(
                "SELECT skill_id, name, level, years FROM profile_skills"
                " WHERE profile_id = ? ORDER BY position",
                (profile_id,),
            ).fetchall()
        return Profile(
            id=row["id"],
            name=row["name"],
            total_years=row["total_years"],
            experience=row["experience"],
            goal=row["goal"],
            added=json.loads(row["added"]),
            removed=json.loads(row["removed"]),
            skills=[ProfileSkill(**dict(s)) for s in skills],
            last_report=(
                GapReport.model_validate_json(row["last_report"]) if row["last_report"] else None
            ),
            last_path=(
                LearningPath.model_validate_json(row["last_path"]) if row["last_path"] else None
            ),
            updated_at=datetime.fromisoformat(row["updated_at"]),
        )

    @staticmethod
    def _write(conn: sqlite3.Connection, profile_id: str, data: ProfileIn, now: str) -> None:
        conn.execute(
            "UPDATE profiles SET name = ?, total_years = ?, experience = ?, goal = ?,"
            " added = ?, removed = ?, updated_at = ? WHERE id = ?",
            (
                data.name,
                data.total_years,
                data.experience,
                data.goal,
                json.dumps(data.added),
                json.dumps(data.removed),
                now,
                profile_id,
            ),
        )
        conn.execute("DELETE FROM profile_skills WHERE profile_id = ?", (profile_id,))
        conn.executemany(
            "INSERT INTO profile_skills (profile_id, position, skill_id, name, level, years)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            [
                (profile_id, i, s.skill_id, s.name, s.level.value, s.years)
                for i, s in enumerate(data.skills)
            ],
        )


def _now() -> str:
    return datetime.now(UTC).isoformat()
