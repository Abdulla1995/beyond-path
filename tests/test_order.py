from datetime import UTC, date, datetime

import pytest
from fastapi.testclient import TestClient

from beyond_path.advisor import AdvisorError, OrderArgument
from beyond_path.main import SKILLS_FILE, create_app
from beyond_path.models import AdvisorStatus, LearningPath, PathStep, Topic
from beyond_path.progress import check_order, compute_progress
from beyond_path.skill_graph import SkillGraph

TODAY = date(2026, 12, 8)
PYTHON, FASTAPI, DOCKER = 75, 430, 13


def step(skill_id: int, name: str, *titles: str) -> PathStep:
    return PathStep(
        skill_id=skill_id,
        name=name,
        from_level=None,
        to_level="intermediate",
        hours=len(titles),
        sessions=0,
        topics=[Topic(title=t, hours=1) for t in titles],
    )


PATH = LearningPath(
    goal="Backend Python developer",
    minutes_per_day=20,
    required_hours=5,
    required_sessions=0,
    finish_date=TODAY,
    already_known=[],
    advisor=AdvisorStatus.USED,
    created_at=datetime(2026, 12, 1, tzinfo=UTC),
    steps=[
        step(PYTHON, "Python", "Syntax", "Typing"),
        step(FASTAPI, "FastAPI", "Routes"),
        step(DOCKER, "Docker", "Images"),
    ],
)


class Arguer:
    def __init__(self, fail: bool = False) -> None:
        self.fail = fail
        self.calls = []

    def argue_order(self, goal, step, topic, prerequisites, profile, background=None):
        self.calls.append((step, topic, prerequisites))
        if self.fail:
            raise AdvisorError("LLM down")
        return OrderArgument(argument="Decorators and type hints come from Python. Your call.")


@pytest.fixture(scope="module")
def graph() -> SkillGraph:
    return SkillGraph.from_file(SKILLS_FILE)


def check(graph, advisor, skill_id, topic, done=None):
    progress = compute_progress(PATH, done or {}, today=TODAY)
    return check_order(PATH, progress, skill_id, topic, graph=graph, advisor=advisor, profile=[])


def test_skipping_a_real_prerequisite_gets_an_ai_argument(graph) -> None:
    advisor = Arguer()
    result = check(graph, advisor, FASTAPI, "Routes")
    assert not result.ok
    assert result.prerequisites == ["Python"]
    assert result.argument.startswith("Decorators")
    assert result.advisor is AdvisorStatus.USED
    assert advisor.calls == [("FastAPI", "Routes", ["Python"])]


def test_rules_argue_when_the_llm_fails(graph) -> None:
    result = check(graph, Arguer(fail=True), FASTAPI, "Routes")
    assert not result.ok
    assert result.advisor is AdvisorStatus.UNAVAILABLE
    assert result.argument.startswith("FastAPI builds on Python, which isn't done yet (0/2 topics)")
    assert "your call" in result.argument


def test_unrelated_or_finished_prerequisites_pass_without_asking(graph) -> None:
    advisor = Arguer()
    assert check(graph, advisor, DOCKER, "Images").ok  # Docker doesn't depend on Python
    done = {PYTHON: {"Syntax": datetime.now(UTC), "Typing": datetime.now(UTC)}}
    assert check(graph, advisor, FASTAPI, "Routes", done).ok
    assert advisor.calls == []


GO = step(52, "Golang", "Basics", "Interfaces", "Goroutines", "Project")
GO_PATH = PATH.model_copy(update={"steps": [GO]})


def check_go(graph, topic, done=None, studied=None, fail=True):
    progress = compute_progress(GO_PATH, done or {}, studied=studied or {}, today=TODAY)
    return check_order(
        GO_PATH, progress, 52, topic, graph=graph, advisor=Arguer(fail=fail), profile=[]
    )


def test_project_before_earlier_topics_is_argued(graph) -> None:
    result = check_go(graph, "Project")
    assert result.prerequisites == ["Basics", "Interfaces", "Goroutines"]
    assert result.argument.startswith("“Project” builds on “Basics”, “Interfaces”, “Goroutines”")


def test_skipping_unstarted_basics_is_argued(graph) -> None:
    assert check_go(graph, "Goroutines").prerequisites == ["Basics"]


def test_middle_topics_are_free_once_basics_started(graph) -> None:
    studied = {52: {"Basics": (20, datetime.now(UTC))}}
    assert check_go(graph, "Goroutines", studied=studied).ok
    assert check_go(graph, "Basics").ok  # the first topic is always fine


def test_check_order_api() -> None:
    class NoAI:
        def suggest(self, *a, **k):
            raise AdvisorError("down")

        def plan_tips(self, *a, **k):
            raise AdvisorError("down")

        def argue_order(self, *a, **k):
            raise AdvisorError("down")

    client = TestClient(create_app(advisor=NoAI()))
    profile = {
        "goal": "Backend Python developer",
        "skills": [{"skill_id": 1, "name": "PHP", "level": "expert", "years": 6}],
    }
    profile_id = client.post("/api/profiles", json=profile).json()["id"]
    client.post(f"/api/profiles/{profile_id}/analysis")
    path = client.post(f"/api/profiles/{profile_id}/path").json()
    fastapi_topic = next(s for s in path["steps"] if s["name"] == "FastAPI")["topics"][0]["title"]

    url = f"/api/profiles/{profile_id}/progress/check-order"
    result = client.post(url, json={"skill_id": FASTAPI, "topic": fastapi_topic}).json()
    assert result["ok"] is False
    assert result["prerequisites"] == ["Python"]
    assert client.post(url, json={"skill_id": 999, "topic": "x"}).status_code == 422
