import math
from datetime import UTC, date, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from beyond_path.advisor import AdvisorError
from beyond_path.main import create_app
from beyond_path.models import AdvisorStatus, LearningPath, PathStep, Topic
from beyond_path.progress import compute_progress, diff_paths

TODAY = date(2026, 12, 8)


def step(skill_id: int, name: str, *topics: tuple[str, float]) -> PathStep:
    return PathStep(
        skill_id=skill_id,
        name=name,
        from_level=None,
        to_level="intermediate",
        hours=sum(h for _, h in topics),
        sessions=0,
        topics=[Topic(title=t, hours=h) for t, h in topics],
    )


def path(*steps: PathStep) -> LearningPath:
    return LearningPath(
        goal="Senior Go developer",
        minutes_per_day=20,
        required_hours=sum(s.hours for s in steps),
        required_sessions=0,
        finish_date=TODAY,
        already_known=[],
        steps=list(steps),
        advisor=AdvisorStatus.USED,
        created_at=datetime(2026, 12, 1, tzinfo=UTC),
    )


GO = step(52, "Golang", ("Syntax", 2.0), ("Interfaces", 3.0), ("Goroutines", 5.0))
DOCKER = step(13, "Docker", ("Images", 1.0), ("Compose", 1.0))


def at(day: int) -> datetime:
    return datetime(2026, 12, day, 9, tzinfo=UTC)


def test_fresh_path_starts_with_the_first_topic() -> None:
    report = compute_progress(path(GO, DOCKER), {}, today=TODAY)
    assert report.percent == 0
    assert report.next.topic == "Syntax"
    assert report.sessions_left == 36  # 12 h in 20-minute sessions
    assert report.message.startswith("Start with")


def test_done_topics_move_next_up_and_mark_steps_done() -> None:
    done = {52: {"Syntax": at(7), "Interfaces": at(7), "Goroutines": at(8)}, 13: {"Images": at(8)}}
    report = compute_progress(path(GO, DOCKER), done, today=TODAY)
    assert report.steps[0].done
    assert not report.steps[1].done
    assert report.next.step == "Docker"
    assert report.next.topic == "Compose"
    assert report.hours_left == 1.0
    assert report.percent == 92
    assert report.message is None  # "Next up" is shown on its own


def test_missed_days_only_move_the_finish_date() -> None:
    done = {52: {"Syntax": at(1)}}
    report = compute_progress(path(GO), done, today=TODAY)
    assert report.message.startswith("Welcome back! Nothing is lost after 7 days away")
    assert report.finish_date == TODAY + timedelta(days=report.sessions_left)


def test_complete_path() -> None:
    done = {13: {"Images": at(8), "Compose": at(8)}}
    report = compute_progress(path(DOCKER), done, today=TODAY)
    assert report.percent == 100
    assert report.next is None
    assert report.message == "Path complete. Well done!"


def test_path_change_keeps_progress_for_skills_still_in_the_path() -> None:
    redis = step(19, "Redis", ("Basics", 1.0))
    done = {52: {"Syntax": at(7)}, 19: {"Basics": at(7)}}
    changes = diff_paths(path(GO, redis), path(GO, DOCKER), done)
    assert changes.kept == ["Golang"]
    assert changes.added == ["Docker"]
    assert changes.removed == ["Redis"]
    assert changes.carried_topics == 1  # Redis progress stays stored but isn't counted
    assert diff_paths(None, path(GO), done) is None


class NoAI:
    def suggest(self, *args, **kwargs):
        raise AdvisorError("LLM down")

    def plan_tips(self, *args, **kwargs):
        raise AdvisorError("LLM down")


@pytest.fixture
def client_with_path() -> tuple[TestClient, str]:
    client = TestClient(create_app(advisor=NoAI()))
    profile = {
        "goal": "Senior Go developer",
        "skills": [{"skill_id": 1, "name": "PHP", "level": "expert", "years": 6}],
    }
    profile_id = client.post("/api/profiles", json=profile).json()["id"]
    client.post(f"/api/profiles/{profile_id}/analysis")
    client.post(f"/api/profiles/{profile_id}/path")
    return client, profile_id


def test_progress_api_marks_and_unmarks_topics(client_with_path) -> None:
    client, profile_id = client_with_path
    first = client.get(f"/api/profiles/{profile_id}/progress").json()
    topic = first["next"]["topic"]
    marked = client.put(
        f"/api/profiles/{profile_id}/progress", json={"skill_id": 52, "topic": topic}
    ).json()
    assert marked["steps"][0]["done_topics"] == [topic]
    assert marked["next"]["topic"] != topic
    unmarked = client.put(
        f"/api/profiles/{profile_id}/progress",
        json={"skill_id": 52, "topic": topic, "done": False},
    ).json()
    assert unmarked["next"]["topic"] == topic


def test_progress_api_rejects_unknown_topics_and_missing_path(client_with_path) -> None:
    client, profile_id = client_with_path
    bad = client.put(
        f"/api/profiles/{profile_id}/progress", json={"skill_id": 52, "topic": "Made up"}
    )
    assert bad.status_code == 422
    other = client.post("/api/profiles", json={"goal": "Data engineer"}).json()["id"]
    assert client.get(f"/api/profiles/{other}/progress").status_code == 409


def test_rebuilt_path_reports_changes_and_keeps_progress(client_with_path) -> None:
    client, profile_id = client_with_path
    topic = client.get(f"/api/profiles/{profile_id}/progress").json()["next"]["topic"]
    client.put(f"/api/profiles/{profile_id}/progress", json={"skill_id": 52, "topic": topic})

    rebuilt = client.post(f"/api/profiles/{profile_id}/path", params={"minutes_per_day": 40}).json()
    assert rebuilt["changes"]["kept"] == ["Golang"]
    assert rebuilt["changes"]["carried_topics"] == 1
    progress = client.get(f"/api/profiles/{profile_id}/progress").json()
    assert progress["steps"][0]["done_topics"] == [topic]


def test_logged_sessions_count_toward_the_topic() -> None:
    studied = {52: {"Syntax": (60, at(8))}}  # 3 of 6 sessions of 20 min
    report = compute_progress(path(GO), {}, studied=studied, today=TODAY)
    syntax = report.steps[0].topics[0]
    assert (syntax.sessions_done, syntax.sessions_total, syntax.done) == (3, 6, False)
    assert report.next.topic == "Syntax"
    assert report.next.sessions_done == 3
    assert report.next.hours == 1.0
    assert report.hours_done == 1.0


def test_topic_is_done_when_its_time_is_used_up() -> None:
    studied = {52: {"Syntax": (120, at(8))}}
    report = compute_progress(path(GO), {}, studied=studied, today=TODAY)
    assert report.steps[0].topics[0].done
    assert report.next.topic == "Interfaces"


def test_a_logged_session_counts_as_activity_for_welcome_back() -> None:
    studied = {52: {"Syntax": (20, at(1))}}
    report = compute_progress(path(GO), {}, studied=studied, today=TODAY)
    assert report.message.startswith("Welcome back!")


def test_session_api_logs_undoes_and_untick_keeps_time(client_with_path) -> None:
    client, profile_id = client_with_path
    url = f"/api/profiles/{profile_id}/progress"
    first = client.get(url).json()["next"]
    topic = {"skill_id": first["skill_id"], "topic": first["topic"]}

    for _ in range(3):
        client.post(f"{url}/sessions", json={})
    assert client.get(url).json()["next"]["sessions_done"] == 3

    undone = client.post(f"{url}/sessions", json={**topic, "undo": True}).json()
    assert undone["next"]["sessions_done"] == 2

    client.put(url, json={**topic, "done": True})
    assert client.get(url).json()["next"]["topic"] != first["topic"]
    client.put(url, json={**topic, "done": False})
    back = client.get(url).json()["next"]
    assert (back["topic"], back["sessions_done"]) == (first["topic"], 2)  # time kept

    bad = client.post(f"{url}/sessions", json={"skill_id": 52, "topic": "Made up"})
    assert bad.status_code == 422


def test_unticking_a_fully_logged_topic_goes_back_one_session(client_with_path) -> None:
    client, profile_id = client_with_path
    url = f"/api/profiles/{profile_id}/progress"
    first = client.get(url).json()["next"]
    topic = {"skill_id": first["skill_id"], "topic": first["topic"]}
    for _ in range(first["sessions_total"]):
        client.post(f"{url}/sessions", json=topic)
    assert client.get(url).json()["next"]["topic"] != first["topic"]  # done by time

    client.put(url, json={**topic, "done": False})
    back = client.get(url).json()["next"]
    assert back["topic"] == first["topic"]
    assert back["sessions_done"] == first["sessions_total"] - 1


def test_undo_never_goes_below_zero(client_with_path) -> None:
    client, profile_id = client_with_path
    url = f"/api/profiles/{profile_id}/progress"
    first = client.get(url).json()["next"]
    topic = {"skill_id": first["skill_id"], "topic": first["topic"]}
    client.post(f"{url}/sessions", json={**topic, "undo": True})
    assert client.get(url).json()["next"]["sessions_done"] == 0


def test_last_session_ignores_undone_topics() -> None:
    studied = {52: {"Syntax": (20, at(7)), "Interfaces": (0, at(8))}}
    report = compute_progress(path(GO), {}, studied=studied, today=TODAY)
    assert report.last_session_at == at(7)


def test_undo_today_leaves_studied_today_false(tmp_path) -> None:
    from beyond_path.models import ProfileIn
    from beyond_path.store import ProfileStore

    store = ProfileStore(tmp_path / "p.db")
    profile_id = store.create(ProfileIn(goal="Senior Go developer")).id
    store.add_session(profile_id, 52, "Syntax", 20, at=at(5))  # an earlier day
    store.add_session(profile_id, 52, "Syntax", 20, at=at(8))  # today, by mistake
    assert store.undo_session(profile_id, 52, "Syntax")

    studied = store.studied_minutes(profile_id)
    assert studied[52]["Syntax"] == (20, at(5))
    report = compute_progress(path(GO), {}, studied=studied, today=TODAY)
    assert report.last_session_at == at(5)  # no longer "studied today"


def test_old_study_time_totals_move_into_the_session_log(tmp_path) -> None:
    import sqlite3

    from beyond_path.store import ProfileStore

    db = tmp_path / "old.db"
    ProfileStore(db)  # creates the current schema
    with sqlite3.connect(db) as conn:
        conn.execute("INSERT INTO profiles (id, created_at, updated_at) VALUES ('p', 'x', 'x')")
        conn.execute(
            "CREATE TABLE study_time (profile_id TEXT, skill_id INTEGER, topic TEXT,"
            " minutes INTEGER, updated_at TEXT)"
        )
        conn.execute(
            "INSERT INTO study_time VALUES ('p', 52, 'Syntax', 60, ?), ('p', 52, 'Empty', 0, ?)",
            (at(6).isoformat(), at(6).isoformat()),
        )

    store = ProfileStore(db)
    assert store.studied_minutes("p") == {52: {"Syntax": (60, at(6))}}
    with sqlite3.connect(db) as conn:
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master")}
    assert "study_time" not in tables


def test_sessions_outside_the_current_path_do_not_count_as_today() -> None:
    studied = {521: {"Basics and setup": (120, at(8))}}  # an earlier path's topic
    report = compute_progress(path(GO), {}, studied=studied, today=TODAY)
    assert report.last_session_at is None
    assert report.last_activity is None
    assert report.message.startswith("Start with")


def test_ticked_topics_report_only_really_logged_sessions() -> None:
    done = {52: {"Syntax": at(8), "Interfaces": at(8)}}
    studied = {52: {"Interfaces": (60, at(8))}}
    recent = [(52, "Interfaces", at(8)), (52, "Interfaces", at(8)), (521, "Other path", at(8))]
    report = compute_progress(path(GO), done, studied=studied, recent=recent, today=TODAY)
    syntax, interfaces = report.steps[0].topics[:2]
    assert (syntax.done, syntax.sessions_logged) == (True, 0)
    assert (interfaces.done, interfaces.sessions_logged) == (True, 3)
    assert [r.topic for r in report.recent_sessions] == ["Interfaces", "Interfaces"]
    assert report.recent_sessions[0].step == "Golang"  # the other path's session doesn't count


def test_ticks_count_only_at_the_level_they_were_made() -> None:
    from beyond_path.models import Level

    docker = DOCKER.model_copy(update={"to_level": Level.ADVANCED})
    done = {13: {"Images": at(7), "Compose": at(7)}}
    levels = {13: {"Images": Level.BEGINNER, "Compose": Level.EXPERT}}
    report = compute_progress(path(docker), done, done_levels=levels, today=TODAY)
    images, compose = report.steps[0].topics
    assert (images.done, images.earlier_level) == (False, Level.BEGINNER)  # too low: not done
    assert (compose.done, compose.earlier_level) == (True, None)  # expert covers advanced
    assert report.next.topic == "Images"


def test_ticks_from_before_the_path_are_marked_earlier() -> None:
    done = {13: {"Images": datetime(2026, 11, 20, tzinfo=UTC), "Compose": at(8)}}
    report = compute_progress(path(DOCKER), done, today=TODAY)  # path built on Dec 1
    images, compose = report.steps[0].topics
    assert images.earlier and not compose.earlier


def test_old_ticks_without_a_level_count_as_beginner(tmp_path) -> None:
    import sqlite3

    from beyond_path.models import Level, ProfileIn
    from beyond_path.store import ProfileStore

    db = tmp_path / "p.db"
    store = ProfileStore(db)
    profile_id = store.create(ProfileIn(goal="DevOps engineer")).id
    store.set_topic(profile_id, 1183, "Basics and setup", True)  # level unknown
    store.set_topic(profile_id, 1183, "Core concepts", True, Level.INTERMEDIATE)
    with sqlite3.connect(db) as conn:
        stored = dict(conn.execute("SELECT topic, level FROM progress").fetchall())
    assert stored == {"Basics and setup": None, "Core concepts": "intermediate"}
    assert store.done_levels(profile_id) == {
        1183: {"Basics and setup": Level.BEGINNER, "Core concepts": Level.INTERMEDIATE}
    }


def test_ticking_via_api_records_the_steps_level(client_with_path) -> None:
    client, profile_id = client_with_path
    url = f"/api/profiles/{profile_id}/progress"
    topic = client.get(url).json()["next"]["topic"]
    marked = client.put(url, json={"skill_id": 52, "topic": topic}).json()
    assert marked["steps"][0]["done_topics"] == [topic]  # Golang advanced tick counts


def test_mark_everything_done_completes_the_path() -> None:
    client = TestClient(create_app(advisor=NoAI()))
    profile = {
        "goal": "Backend Python developer",
        "skills": [{"skill_id": 1, "name": "PHP", "level": "expert", "years": 6}],
    }
    profile_id = client.post("/api/profiles", json=profile).json()["id"]
    assert client.post(f"/api/profiles/{profile_id}/progress/complete").status_code == 409
    client.post(f"/api/profiles/{profile_id}/analysis")
    client.post(f"/api/profiles/{profile_id}/path")

    progress = client.post(f"/api/profiles/{profile_id}/progress/complete").json()
    assert progress["percent"] == 100
    assert progress["next"] is None
    assert all(step["done"] for step in progress["steps"])


def test_missed_days_suggest_more_minutes_to_keep_the_planned_date() -> None:
    # 10 h at 20 min a day = 30 sessions; the plan left only 27 days.
    planned = path(GO).model_copy(update={"finish_date": TODAY + timedelta(days=27)})
    catch_up = compute_progress(planned, {}, today=TODAY).catch_up
    assert catch_up.days_behind == 3
    assert catch_up.minutes_per_day == 25  # 600 min / 27 days → 23, rounded up to 5
    assert math.ceil(600 / catch_up.minutes_per_day) <= 27  # the date really holds


def test_no_catch_up_when_on_plan_or_when_the_date_cannot_be_kept() -> None:
    on_plan = path(GO).model_copy(update={"finish_date": TODAY + timedelta(days=30)})
    assert compute_progress(on_plan, {}, today=TODAY).catch_up is None

    past = path(GO).model_copy(update={"finish_date": TODAY})
    catch_up = compute_progress(past, {}, today=TODAY).catch_up
    assert catch_up.days_behind == 30
    assert catch_up.minutes_per_day is None  # no days left before the planned date


def test_rebuilt_path_plans_only_the_work_left() -> None:
    client = TestClient(create_app(advisor=NoAI()))
    profile = {
        "goal": "Backend Python developer",
        "skills": [{"skill_id": 1, "name": "PHP", "level": "expert", "years": 6}],
    }
    profile_id = client.post("/api/profiles", json=profile).json()["id"]
    client.post(f"/api/profiles/{profile_id}/analysis")
    first = client.post(f"/api/profiles/{profile_id}/path", params={"minutes_per_day": 60}).json()
    step = first["steps"][0]
    client.put(
        f"/api/profiles/{profile_id}/progress",
        json={"skill_id": step["skill_id"], "topic": step["topics"][0]["title"], "done": True},
    )
    rebuilt = client.post(f"/api/profiles/{profile_id}/path", params={"minutes_per_day": 60}).json()
    progress = client.get(f"/api/profiles/{profile_id}/progress").json()
    assert rebuilt["finish_date"] == progress["finish_date"] < first["finish_date"]
    assert progress["catch_up"] is None


def test_skip_days_for_demo_puts_the_path_behind_plan() -> None:
    client = TestClient(create_app(advisor=NoAI()))
    profile = {
        "goal": "Backend Python developer",
        "skills": [{"skill_id": 1, "name": "PHP", "level": "expert", "years": 6}],
    }
    profile_id = client.post("/api/profiles", json=profile).json()["id"]
    client.post(f"/api/profiles/{profile_id}/analysis")
    client.post(f"/api/profiles/{profile_id}/path", params={"minutes_per_day": 60})
    client.post(f"/api/profiles/{profile_id}/progress/sessions", json={})

    progress = client.post(f"/api/profiles/{profile_id}/demo/skip-days", params={"days": 3}).json()
    assert progress["catch_up"]["days_behind"] == 2  # one of the three days was studied
    assert progress["catch_up"]["minutes_per_day"] > 60
    assert progress["message"].startswith("Welcome back!")
