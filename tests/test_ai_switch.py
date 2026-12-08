"""The page's AI switch (D2): off behaves exactly like an LLM outage, for that request only."""

from fastapi.testclient import TestClient

from beyond_path.advisor import GoalSuggestion, PathTips, StepTip, SuggestedSkill
from beyond_path.main import AI_HEADER, create_app

OFF = {AI_HEADER: "off"}

PHP_DEV = {
    "name": "Aysel",
    "total_years": 6,
    "goal": "Backend Python developer",
    "skills": [{"skill_id": 1, "name": "PHP", "level": "expert", "years": 6}],
}


class WorkingAdvisor:
    """An LLM that always answers, and counts how often it was asked."""

    def __init__(self) -> None:
        self.calls = 0

    def suggest(self, goal, template, profile, background=None) -> GoalSuggestion:
        self.calls += 1
        return GoalSuggestion(
            in_scope=True,
            reason="ok",
            skills=[SuggestedSkill(skill_id=19, min_level="beginner", reason="caching")],
        )

    def plan_tips(self, goal, steps, profile, background=None) -> PathTips:
        self.calls += 1
        return PathTips(steps=[StepTip(skill_id=s.skill_id, tip="AI tip.") for s in steps])


def test_ai_off_gives_the_rule_based_result_and_never_calls_the_llm() -> None:
    advisor = WorkingAdvisor()
    client = TestClient(create_app(advisor=advisor))
    profile_id = client.post("/api/profiles", json=PHP_DEV).json()["id"]

    on = client.post(f"/api/profiles/{profile_id}/analysis").json()
    assert on["advisor"] == "used"
    client.post(f"/api/profiles/{profile_id}/path")
    asked = advisor.calls

    # Off: the saved AI answer and saved AI tips are not reused either.
    off = client.post(f"/api/profiles/{profile_id}/analysis", headers=OFF).json()
    assert off["advisor"] == "unavailable"
    assert all(item["source"] != "ai" for item in off["items"])
    path = client.post(f"/api/profiles/{profile_id}/path", headers=OFF).json()
    assert path["advisor"] == "unavailable"
    assert all(step["tip"] is None for step in path["steps"])
    assert advisor.calls == asked


def test_ai_off_for_one_request_leaves_others_on() -> None:
    client = TestClient(create_app(advisor=WorkingAdvisor()))
    body = {**PHP_DEV}
    assert client.post("/api/gap-analysis", json=body, headers=OFF).json()["advisor"] == (
        "unavailable"
    )
    assert client.post("/api/gap-analysis", json=body).json()["advisor"] == "used"
