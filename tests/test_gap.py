from types import SimpleNamespace

import anthropic
import pytest
from fastapi.testclient import TestClient

from beyond_path.advisor import (
    AdvisorError,
    ClaudeAdvisor,
    GoalSuggestion,
    SuggestedSkill,
)
from beyond_path.gap import analyze
from beyond_path.goals import GoalCatalog
from beyond_path.main import GOALS_FILE, SKILLS_FILE, create_app
from beyond_path.models import (
    AdvisorStatus,
    GapStatus,
    GoalTemplate,
    Level,
    ProfileSkill,
    Source,
)
from beyond_path.skill_graph import SkillGraph

PYTHON, FASTAPI, POSTGRES, REDIS, LINUX = 75, 430, 14, 19, 204


class FailingAdvisor:
    def suggest(
        self, goal: str, template: GoalTemplate | None, profile: list[ProfileSkill]
    ) -> GoalSuggestion:
        raise AdvisorError("LLM down")


class StubAdvisor:
    def __init__(self, suggestion: GoalSuggestion) -> None:
        self.suggestion = suggestion

    def suggest(
        self, goal: str, template: GoalTemplate | None, profile: list[ProfileSkill]
    ) -> GoalSuggestion:
        return self.suggestion


@pytest.fixture(scope="module")
def graph() -> SkillGraph:
    return SkillGraph.from_file(SKILLS_FILE)


@pytest.fixture(scope="module")
def catalog() -> GoalCatalog:
    return GoalCatalog.from_file(GOALS_FILE)


@pytest.fixture
def php_dev() -> list[ProfileSkill]:
    return [
        ProfileSkill(skill_id=1, name="PHP", level=Level.EXPERT, years=5),
        ProfileSkill(skill_id=233, name="Git", level=Level.ADVANCED, years=5),
        ProfileSkill(skill_id=377, name="REST API", level=Level.INTERMEDIATE, years=3),
        ProfileSkill(skill_id=POSTGRES, name="PostgreSQL", level=Level.BEGINNER, years=1),
    ]


def test_template_gap_without_llm(graph, catalog, php_dev) -> None:
    report = analyze(
        "Backend Python developer",
        php_dev,
        graph=graph,
        catalog=catalog,
        advisor=FailingAdvisor(),
    )
    assert report.in_scope
    assert report.advisor is AdvisorStatus.UNAVAILABLE
    status = {i.skill_id: i.status for i in report.items}
    assert status[PYTHON] is GapStatus.MISSING
    assert status[POSTGRES] is GapStatus.BELOW_LEVEL
    assert status[233] is GapStatus.HAS


def test_goal_typo_matches_template(catalog) -> None:
    assert catalog.match("backend pyhton developer").id == "backend-python"
    assert catalog.match("  DEVOPS ").id == "devops"


def test_llm_suggestion_is_added_and_invented_ids_dropped(graph, catalog, php_dev) -> None:
    advisor = StubAdvisor(
        GoalSuggestion(
            in_scope=True,
            reason="ok",
            skills=[
                SuggestedSkill(skill_id=LINUX, min_level=Level.INTERMEDIATE, reason="deploys"),
                SuggestedSkill(skill_id=999_999, min_level=Level.BEGINNER, reason="invented"),
            ],
        )
    )
    report = analyze(
        "Backend Python developer", php_dev, graph=graph, catalog=catalog, advisor=advisor
    )
    sources = {i.skill_id: i.source for i in report.items}
    assert sources[LINUX] is Source.AI
    assert sources[PYTHON] is Source.TEMPLATE
    assert 999_999 not in sources
    assert report.advisor is AdvisorStatus.USED


def test_user_can_add_and_remove_skills(graph, catalog, php_dev) -> None:
    report = analyze(
        "Backend Python developer",
        php_dev,
        graph=graph,
        catalog=catalog,
        advisor=FailingAdvisor(),
        added=[LINUX],
        removed=[REDIS],
    )
    sources = {i.skill_id: i.source for i in report.items}
    assert sources[LINUX] is Source.USER
    assert REDIS not in sources


@pytest.mark.parametrize(
    "advisor",
    [
        FailingAdvisor(),
        StubAdvisor(GoalSuggestion(in_scope=False, reason="Not a tech role.")),
        StubAdvisor(
            GoalSuggestion(
                in_scope=True,
                reason="?",
                skills=[
                    SuggestedSkill(
                        skill_id=999_999, min_level=Level.BEGINNER, reason="Saddle care"
                    ),
                ],
            )
        ),
    ],
)
def test_off_graph_goal_never_gets_invented_path(graph, catalog, php_dev, advisor) -> None:
    report = analyze("Chief Accountant", php_dev, graph=graph, catalog=catalog, advisor=advisor)
    assert not report.in_scope
    assert report.items == []
    assert "couldn't match" in report.message


def _client_raising(exc: Exception) -> SimpleNamespace:
    def parse(**_: object) -> None:
        raise exc

    return SimpleNamespace(beta=SimpleNamespace(messages=SimpleNamespace(parse=parse)))


def test_claude_advisor_wraps_sdk_errors(graph) -> None:
    advisor = ClaudeAdvisor(graph, client=_client_raising(anthropic.AnthropicError("timeout")))
    with pytest.raises(AdvisorError):
        advisor.suggest("Data engineer", None, [])


def test_claude_advisor_treats_refusal_as_failure(graph) -> None:
    response = SimpleNamespace(stop_reason="refusal", parsed_output=None)
    client = SimpleNamespace(
        beta=SimpleNamespace(messages=SimpleNamespace(parse=lambda **_: response))
    )
    with pytest.raises(AdvisorError):
        ClaudeAdvisor(graph, client=client).suggest("Data engineer", None, [])


def test_gap_api_reports_fallback() -> None:
    client = TestClient(create_app(advisor=FailingAdvisor()))
    body = client.post(
        "/api/gap-analysis",
        json={
            "goal": "Data engineer",
            "skills": [{"skill_id": 75, "name": "Python", "level": "advanced", "years": 2}],
        },
    ).json()
    assert body["in_scope"] is True
    assert body["advisor"] == "unavailable"
    assert any(i["name"] == "Pandas" and i["status"] == "missing" for i in body["items"])


def test_gap_api_rejects_oversized_goal() -> None:
    client = TestClient(create_app(advisor=FailingAdvisor()))
    assert client.post("/api/gap-analysis", json={"goal": "x" * 201}).status_code == 422


def test_goal_templates_only_reference_graph_skills(graph, catalog) -> None:
    unknown = [
        (t.id, r.skill_id)
        for t in catalog.templates
        for r in t.skills
        if r.skill_id not in graph.skills
    ]
    assert unknown == []


def test_claude_advisor_without_credentials_falls_back(graph, monkeypatch) -> None:
    for var in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN"):
        monkeypatch.delenv(var, raising=False)
    client = anthropic.Anthropic(api_key=None, max_retries=0)
    with pytest.raises(AdvisorError):
        ClaudeAdvisor(graph, client=client).suggest("Data engineer", None, [])


@pytest.mark.parametrize(
    ("goal", "expected"),
    [
        ("Lern Go lang", ["Golang"]),
        ("learn kotln", ["Android", "Kotlin"]),
        ("move to Angular", ["JavaScript", "TypeScript", "Angular"]),
        ("I want k8s skills", ["Kubernetes"]),
        ("switch to C#", [".NET", "C#"]),
    ],
)
def test_stack_goal_without_llm(graph, catalog, goal, expected) -> None:
    report = analyze(goal, [], graph=graph, catalog=catalog, advisor=FailingAdvisor())
    assert report.in_scope
    assert [i.name for i in report.items] == expected


def test_off_graph_goal_has_no_stack_match(graph) -> None:
    assert graph.find_in_text("Chief Accountant") is None


def test_gap_api_rejects_unknown_skill_ids() -> None:
    client = TestClient(create_app(advisor=FailingAdvisor()))
    response = client.post(
        "/api/gap-analysis", json={"goal": "Lern Go lang", "added": [0], "removed": [0]}
    )
    assert response.status_code == 422
    assert "[0]" in response.json()["detail"]


def test_unrecognised_goal_keeps_user_skills_but_says_so(graph, catalog) -> None:
    report = analyze(
        "asdsdsd", [], graph=graph, catalog=catalog, advisor=FailingAdvisor(), added=[LINUX]
    )
    assert not report.in_scope
    assert "Showing only the skills you added" in report.message
    assert [(i.name, i.source) for i in report.items] == [("Linux", Source.USER)]


def test_llm_skills_ignored_when_it_says_out_of_scope(graph, catalog) -> None:
    advisor = StubAdvisor(
        GoalSuggestion(
            in_scope=False,
            reason="Not a tech role.",
            skills=[
                SuggestedSkill(skill_id=LINUX, min_level=Level.BEGINNER, reason="?"),
            ],
        )
    )
    report = analyze("Chief Accountant", [], graph=graph, catalog=catalog, advisor=advisor)
    assert not report.in_scope
    assert report.items == []
    assert report.message.endswith("Not a tech role.")


def test_removed_skills_are_reported_as_skipped(graph, catalog, php_dev) -> None:
    report = analyze(
        "Backend Python developer",
        php_dev,
        graph=graph,
        catalog=catalog,
        advisor=FailingAdvisor(),
        added=[LINUX],
        removed=[PYTHON, LINUX, 999],
    )
    assert PYTHON not in {i.skill_id for i in report.items}
    skipped = {s.name: s.core for s in report.skipped}
    assert skipped == {"Python": True, "Linux": False}


def test_gap_api_returns_core_flag_for_skipped() -> None:
    client = TestClient(create_app(advisor=FailingAdvisor()))
    body = client.post(
        "/api/gap-analysis", json={"goal": "Backend Python developer", "removed": [PYTHON]}
    ).json()
    assert body["skipped"] == [
        {"skill_id": PYTHON, "name": "Python", "source": "template", "core": True}
    ]


def test_templates_never_list_umbrella_areas(graph, catalog) -> None:
    assert not [
        (t.id, r.skill_id) for t in catalog.templates for r in t.skills if graph.is_area(r.skill_id)
    ]


def test_flutter_goal_reports_area_not_mobile_step(graph, catalog) -> None:
    report = analyze(
        "Mobile Flutter developer", [], graph=graph, catalog=catalog, advisor=FailingAdvisor()
    )
    assert report.area == "Mobile"
    assert "Mobile" not in {i.name for i in report.items}


def test_area_goal_becomes_its_skills(graph, catalog) -> None:
    report = analyze("learn mobile", [], graph=graph, catalog=catalog, advisor=FailingAdvisor())
    assert report.area == "Mobile"
    assert [i.name for i in report.items] == ["Firebase"]


def test_llm_cannot_suggest_areas(graph, catalog) -> None:
    advisor = StubAdvisor(
        GoalSuggestion(
            in_scope=True,
            reason="ok",
            skills=[
                SuggestedSkill(skill_id=388, min_level=Level.BEGINNER, reason="Mobile"),
                SuggestedSkill(skill_id=LINUX, min_level=Level.BEGINNER, reason="Linux"),
            ],
        )
    )
    report = analyze("Backend Python developer", [], graph=graph, catalog=catalog, advisor=advisor)
    names = {i.name for i in report.items}
    assert "Mobile" not in names
    assert "Linux" in names


def test_claude_advisor_caps_and_clips_long_answers(graph) -> None:
    answer = GoalSuggestion(
        in_scope=True,
        reason="x" * 500,
        skills=[
            SuggestedSkill(skill_id=i, min_level=Level.BEGINNER, reason="y" * 300)
            for i in (13, 19, 204, 97, 88)
        ],
    )
    response = SimpleNamespace(stop_reason="end_turn", parsed_output=answer)
    client = SimpleNamespace(
        beta=SimpleNamespace(messages=SimpleNamespace(parse=lambda **_: response))
    )
    result = ClaudeAdvisor(graph, client=client).suggest("Data engineer", None, [])
    assert len(result.skills) == 3
    assert len(result.reason) == 200
    assert all(len(s.reason) == 200 for s in result.skills)
