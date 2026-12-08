import pytest
from fastapi.testclient import TestClient

from beyond_path.advisor import AdvisorError, GoalSuggestion, SkillMatch, SuggestedSkill
from beyond_path.advisor_cache import CachedAdvisor
from beyond_path.main import create_app
from beyond_path.models import GoalTemplate, Level, ProfileSkill


class CountingAdvisor:
    """Returns a different suggestion on every call, like a real LLM can."""

    def __init__(self, fail: bool = False) -> None:
        self.calls = 0
        self.fail = fail

    def suggest(
        self,
        goal: str,
        template: GoalTemplate | None,
        profile: list[ProfileSkill],
        background: object = None,
    ) -> GoalSuggestion:
        self.calls += 1
        if self.fail:
            raise AdvisorError("LLM down")
        extra = [13, 19, 204][(self.calls - 1) % 3]
        return GoalSuggestion(
            in_scope=True,
            reason="ok",
            skills=[SuggestedSkill(skill_id=extra, min_level=Level.BEGINNER, reason="r")],
        )

    def match_skill(self, text: str) -> SkillMatch:
        self.calls += 1
        return SkillMatch(skill_id=9, reason="React")


def php(level: Level = Level.ADVANCED) -> list[ProfileSkill]:
    return [ProfileSkill(skill_id=1, name="PHP", level=level, years=5)]


def test_same_goal_and_profile_reuse_the_answer() -> None:
    inner = CountingAdvisor()
    cached = CachedAdvisor(inner)
    first = cached.suggest("Data engineer", None, php())
    again = cached.suggest("  data   ENGINEER ", None, php())
    assert again == first
    assert inner.calls == 1


def test_changed_profile_asks_again() -> None:
    inner = CountingAdvisor()
    cached = CachedAdvisor(inner)
    cached.suggest("Data engineer", None, php())
    cached.suggest("Data engineer", None, php(Level.EXPERT))
    assert inner.calls == 2


def test_forget_forces_a_fresh_answer() -> None:
    inner = CountingAdvisor()
    cached = CachedAdvisor(inner)
    first = cached.suggest("Data engineer", None, php())
    cached.forget("Data engineer", php())
    assert cached.suggest("Data engineer", None, php()) != first
    assert inner.calls == 2


def test_failures_are_not_cached() -> None:
    inner = CountingAdvisor(fail=True)
    cached = CachedAdvisor(inner)
    for _ in range(2):
        with pytest.raises(AdvisorError):
            cached.suggest("Data engineer", None, php())
    assert inner.calls == 2


def test_cache_is_bounded() -> None:
    inner = CountingAdvisor()
    cached = CachedAdvisor(inner, max_entries=2)
    for text in ("a", "b", "c", "a"):
        cached.match_skill(text)
    assert inner.calls == 4  # "a" was evicted by "c"


def test_custom_skills_without_id_can_be_cached() -> None:
    profile = [*php(), ProfileSkill(skill_id=None, name="Rust", level=Level.BEGINNER, years=1)]
    cached = CachedAdvisor(CountingAdvisor())
    assert cached.suggest("Data engineer", None, profile) is not None


def test_gap_api_is_stable_and_refreshable() -> None:
    inner = CountingAdvisor()
    client = TestClient(create_app(advisor=inner))
    body = {
        "goal": "Data engineer",
        "skills": [{"skill_id": 1, "name": "PHP", "level": "advanced", "years": 5}],
    }

    def ai_skills(payload: dict) -> set[str]:
        items = client.post("/api/gap-analysis", json=payload).json()["items"]
        return {i["name"] for i in items if i["source"] == "ai"}

    first = ai_skills(body)
    assert ai_skills(body) == first
    assert inner.calls == 1
    assert ai_skills({**body, "refresh_ai": True}) != first
    assert inner.calls == 2


def test_entries_expire_after_ttl() -> None:
    now = [0.0]
    inner = CountingAdvisor()
    cached = CachedAdvisor(inner, ttl=60, clock=lambda: now[0])
    cached.suggest("Data engineer", None, php())
    now[0] = 59.0
    cached.suggest("Data engineer", None, php())
    assert inner.calls == 1
    now[0] = 60.0
    cached.suggest("Data engineer", None, php())
    assert inner.calls == 2


def test_removing_and_readding_skill_with_other_years_asks_again() -> None:
    inner = CountingAdvisor()
    cached = CachedAdvisor(inner)
    four_years = [ProfileSkill(skill_id=1, name="PHP", level=Level.ADVANCED, years=4)]
    cached.suggest("Data engineer", None, php())
    cached.suggest("Data engineer", None, four_years)
    assert inner.calls == 2
