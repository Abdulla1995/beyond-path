"""SQLite storage for profiles (see D6).

One connection per operation keeps it safe under FastAPI's thread pool.
"""

import json
import sqlite3
import uuid
from collections.abc import Iterator
from contextlib import closing, contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path

from beyond_path.advisor import GoalSuggestion
from beyond_path.models import (
    GapReport,
    LearningPath,
    Level,
    Profile,
    ProfileIn,
    ProfileSkill,
)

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
CREATE TABLE IF NOT EXISTS study_sessions (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    profile_id  TEXT NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
    skill_id    INTEGER NOT NULL,
    topic       TEXT NOT NULL,
    minutes     INTEGER NOT NULL CHECK (minutes > 0),
    logged_at   TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS study_sessions_topic
    ON study_sessions (profile_id, skill_id, topic, logged_at);
CREATE TABLE IF NOT EXISTS progress (
    profile_id  TEXT NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
    skill_id    INTEGER NOT NULL,
    topic       TEXT NOT NULL,
    done_at     TEXT NOT NULL,
    level       TEXT,
    PRIMARY KEY (profile_id, skill_id, topic)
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
            # Ticks made before levels were recorded have no level (treated as beginner).
            progress_columns = {row["name"] for row in conn.execute("PRAGMA table_info(progress)")}
            if "level" not in progress_columns:
                conn.execute("ALTER TABLE progress ADD COLUMN level TEXT")
            # Before the session log, time was one total per topic: keep it as one session.
            tables = {row["name"] for row in conn.execute("SELECT name FROM sqlite_master")}
            if "study_time" in tables:
                conn.execute(
                    "INSERT INTO study_sessions (profile_id, skill_id, topic, minutes, logged_at)"
                    " SELECT profile_id, skill_id, topic, minutes, updated_at FROM study_time"
                    " WHERE minutes > 0"
                )
                conn.execute("DROP TABLE study_time")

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

    def shift_history(self, profile_id: str, delta: timedelta) -> None:
        """Move every session and tick back in time (the demo's "skip days")."""
        with self._connect() as conn:
            for row in conn.execute(
                "SELECT id, logged_at FROM study_sessions WHERE profile_id = ?", (profile_id,)
            ).fetchall():
                at = datetime.fromisoformat(row["logged_at"]) - delta
                conn.execute(
                    "UPDATE study_sessions SET logged_at = ? WHERE id = ?",
                    (at.isoformat(), row["id"]),
                )
            for row in conn.execute(
                "SELECT skill_id, topic, done_at FROM progress WHERE profile_id = ?",
                (profile_id,),
            ).fetchall():
                at = datetime.fromisoformat(row["done_at"]) - delta
                conn.execute(
                    "UPDATE progress SET done_at = ?"
                    " WHERE profile_id = ? AND skill_id = ? AND topic = ?",
                    (at.isoformat(), profile_id, row["skill_id"], row["topic"]),
                )

    def save_path(self, profile_id: str, path: LearningPath) -> None:
        with self._connect() as conn:
            conn.execute(
                "UPDATE profiles SET last_path = ?, updated_at = ? WHERE id = ?",
                (path.model_dump_json(), _now(), profile_id),
            )

    def set_topic(
        self,
        profile_id: str,
        skill_id: int,
        topic: str,
        done: bool,
        level: Level | None = None,
    ) -> None:
        """Mark a topic done (at the step's target level) or not done (D8)."""
        with self._connect() as conn:
            if done:
                conn.execute(
                    "INSERT INTO progress (profile_id, skill_id, topic, done_at, level)"
                    " VALUES (?, ?, ?, ?, ?)"
                    " ON CONFLICT (profile_id, skill_id, topic)"
                    " DO UPDATE SET done_at = excluded.done_at, level = excluded.level",
                    (profile_id, skill_id, topic, _now(), level.value if level else None),
                )
            else:
                # Unticking only removes the mark; logged study time is never deleted.
                conn.execute(
                    "DELETE FROM progress WHERE profile_id = ? AND skill_id = ? AND topic = ?",
                    (profile_id, skill_id, topic),
                )

    def add_session(
        self,
        profile_id: str,
        skill_id: int,
        topic: str,
        minutes: int,
        at: datetime | None = None,
    ) -> None:
        """Log one study session for a topic (D8)."""
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO study_sessions (profile_id, skill_id, topic, minutes, logged_at)"
                " VALUES (?, ?, ?, ?, ?)",
                (profile_id, skill_id, topic, minutes, (at or datetime.now(UTC)).isoformat()),
            )

    def undo_session(self, profile_id: str, skill_id: int, topic: str) -> bool:
        """Remove the latest session of a topic; False if there was none."""
        with self._connect() as conn:
            deleted = conn.execute(
                "DELETE FROM study_sessions WHERE id = ("
                " SELECT id FROM study_sessions"
                " WHERE profile_id = ? AND skill_id = ? AND topic = ?"
                " ORDER BY logged_at DESC, id DESC LIMIT 1)",
                (profile_id, skill_id, topic),
            )
            return deleted.rowcount > 0

    def cap_minutes(self, profile_id: str, skill_id: int, topic: str, minutes: int) -> None:
        """Drop the latest sessions of a topic until its time is at most `minutes`."""
        while self._topic_minutes(profile_id, skill_id, topic) > minutes:
            if not self.undo_session(profile_id, skill_id, topic):
                break

    def _topic_minutes(self, profile_id: str, skill_id: int, topic: str) -> int:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT COALESCE(SUM(minutes), 0) AS total FROM study_sessions"
                " WHERE profile_id = ? AND skill_id = ? AND topic = ?",
                (profile_id, skill_id, topic),
            ).fetchone()
        return row["total"]

    def sessions_since(self, profile_id: str, since: datetime) -> list[tuple[int, str, datetime]]:
        """Individual sessions after `since`: (skill id, topic, logged at)."""
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT skill_id, topic, logged_at FROM study_sessions"
                " WHERE profile_id = ? AND logged_at >= ? ORDER BY logged_at",
                (profile_id, since.isoformat()),
            ).fetchall()
        return [(r["skill_id"], r["topic"], datetime.fromisoformat(r["logged_at"])) for r in rows]

    def studied_minutes(self, profile_id: str) -> dict[int, dict[str, tuple[int, datetime]]]:
        """Skill id → topic → (total minutes, time of the latest session)."""
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT skill_id, topic, SUM(minutes) AS minutes, MAX(logged_at) AS last"
                " FROM study_sessions WHERE profile_id = ? GROUP BY skill_id, topic",
                (profile_id,),
            ).fetchall()
        studied: dict[int, dict[str, tuple[int, datetime]]] = {}
        for row in rows:
            studied.setdefault(row["skill_id"], {})[row["topic"]] = (
                row["minutes"],
                datetime.fromisoformat(row["last"]),
            )
        return studied

    def done_topics(self, profile_id: str) -> dict[int, dict[str, datetime]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT skill_id, topic, done_at FROM progress WHERE profile_id = ?", (profile_id,)
            ).fetchall()
        done: dict[int, dict[str, datetime]] = {}
        for row in rows:
            done.setdefault(row["skill_id"], {})[row["topic"]] = datetime.fromisoformat(
                row["done_at"]
            )
        return done

    def done_levels(self, profile_id: str) -> dict[int, dict[str, Level]]:
        """The level each ticked topic was finished at; unknown (older ticks) is beginner."""
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT skill_id, topic, level FROM progress WHERE profile_id = ?", (profile_id,)
            ).fetchall()
        levels: dict[int, dict[str, Level]] = {}
        for row in rows:
            level = Level(row["level"]) if row["level"] else Level.BEGINNER
            levels.setdefault(row["skill_id"], {})[row["topic"]] = level
        return levels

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
