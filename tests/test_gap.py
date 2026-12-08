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

PYTHON, FASTAPI, POSTGRES, DOCKER, LINUX = 75, 430, 14, 13, 204


class FailingAdvisor:
    def suggest(
        self,
        goal: str,
        template: GoalTemplate | None,
        profile: list[ProfileSkill],
        background: object = None,
    ) -> GoalSuggestion:
        raise AdvisorError("LLM down")


class StubAdvisor:
    def __init__(self, suggestion: GoalSuggestion) -> None:
        self.suggestion = suggestion

    def suggest(
        self,
        goal: str,
        template: GoalTemplate | None,
        profile: list[ProfileSkill],
        background: object = None,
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
        removed=[DOCKER],
    )
    sources = {i.skill_id: i.source for i in report.items}
    assert sources[LINUX] is Source.USER
    assert DOCKER not in sources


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


@pytest.mark.parametrize(
    ("goal", "template", "golang_level"),
    [
        ("To be Senior go lang developer", "Learn Golang", Level.ADVANCED),
        ("learn go", "Learn Golang", Level.INTERMEDIATE),
        ("junior golang developer", "Learn Golang", Level.BEGINNER),
    ],
)
def test_seniority_shifts_stack_goal_level(graph, catalog, goal, template, golang_level) -> None:
    report = analyze(goal, [], graph=graph, catalog=catalog, advisor=FailingAdvisor())
    assert report.matched_template == template
    assert next(i for i in report.items if i.name == "Golang").required_level is golang_level


def test_senior_role_template_matches_and_levels_up(graph, catalog) -> None:
    report = analyze(
        "I want to be a Senior Backend Python developer",
        [],
        graph=graph,
        catalog=catalog,
        advisor=FailingAdvisor(),
    )
    assert report.matched_template == "Backend Python developer"
    assert report.seniority == "senior"
    levels = {i.name: i.required_level for i in report.items}
    assert levels["Python"] is Level.ADVANCED  # senior never goes past advanced
    assert levels["Docker"] is Level.INTERMEDIATE  # beginner + 1


def test_no_seniority_keeps_template_levels(graph, catalog) -> None:
    report = analyze(
        "Backend Python developer", [], graph=graph, catalog=catalog, advisor=FailingAdvisor()
    )
    assert report.seniority is None
    assert {i.name: i.required_level for i in report.items}["Python"] is Level.ADVANCED


def test_fuzzy_goal_match_ignores_shared_role_words(catalog) -> None:
    assert catalog.match("golang developer") is None
    assert catalog.match("backend pyhton developer").id == "backend-python"


def test_ai_suggestions_are_optional_and_explained(graph, catalog) -> None:
    advisor = StubAdvisor(
        GoalSuggestion(
            in_scope=True,
            reason="ok",
            skills=[
                SuggestedSkill(
                    skill_id=88, min_level=Level.INTERMEDIATE, reason="Go services run on k8s."
                ),
            ],
        )
    )
    report = analyze("Senior Go developer", [], graph=graph, catalog=catalog, advisor=advisor)
    items = {i.name: i for i in report.items}
    assert items["Kubernetes"].optional
    assert items["Kubernetes"].note == "AI: Go services run on k8s."
    assert not items["Golang"].optional


def test_out_of_scope_message_quotes_the_users_goal(graph, catalog) -> None:
    report = analyze(
        "Accounting in Petrol sector", [], graph=graph, catalog=catalog, advisor=FailingAdvisor()
    )
    assert report.message.startswith("We couldn't match “Accounting in Petrol sector”")


def test_in_path_flags_follow_the_users_choices(graph, catalog, php_dev) -> None:
    advisor = StubAdvisor(
        GoalSuggestion(
            in_scope=True,
            reason="ok",
            skills=[
                SuggestedSkill(skill_id=LINUX, min_level=Level.BEGINNER, reason="servers"),
                SuggestedSkill(skill_id=97, min_level=Level.BEGINNER, reason="scripts"),
            ],
        )
    )
    report = analyze(
        "Backend Python developer",
        php_dev,
        graph=graph,
        catalog=catalog,
        advisor=advisor,
        added=[LINUX],
    )
    items = {i.name: i for i in report.items}
    assert items["Python"].in_path  # required gap
    assert not items["Git"].in_path  # already have it
    assert items["Linux"].in_path and not items["Linux"].optional  # recommendation added
    assert not items["Bash"].in_path and items["Bash"].optional  # recommendation not added


def test_reports_saved_before_in_path_get_the_default_rule() -> None:
    from beyond_path.models import GapItem

    old = {
        "skill_id": 75,
        "name": "Python",
        "required_level": "advanced",
        "current_level": None,
        "status": "missing",
        "source": "template",
    }
    assert GapItem.model_validate(old).in_path
    assert not GapItem.model_validate({**old, "source": "ai"}).in_path
    assert not GapItem.model_validate({**old, "status": "has", "current_level": "expert"}).in_path
    assert not GapItem.model_validate({**old, "in_path": False}).in_path


def test_every_template_skill_explains_why(catalog) -> None:
    assert not [(t.id, r.skill_id) for t in catalog.templates for r in t.skills if not r.why]


def test_template_reason_is_shown_and_js_developer_likely_knows_typescript(graph, catalog) -> None:
    from beyond_path.inference import load_rules
    from beyond_path.main import RULES_FILE

    js = [ProfileSkill(skill_id=7, name="JavaScript", level=Level.ADVANCED, years=5)]
    report = analyze(
        "Backend Node.js developer",
        js,
        graph=graph,
        catalog=catalog,
        advisor=FailingAdvisor(),
        rules=load_rules(RULES_FILE),
    )
    items = {i.name: i for i in report.items}
    assert items["Express.js"].note.startswith("The baseline Node.js web framework")
    typescript = items["TypeScript"]
    assert typescript.status is GapStatus.BELOW_LEVEL  # likely beginner, needs intermediate
    assert typescript.current_level is Level.BEGINNER
    assert "JavaScript" in typescript.note


def test_qa_template_needs_javascript_not_typescript(graph, catalog) -> None:
    js = [ProfileSkill(skill_id=7, name="JavaScript", level=Level.ADVANCED, years=5)]
    report = analyze(
        "QA automation engineer", js, graph=graph, catalog=catalog, advisor=FailingAdvisor()
    )
    items = {i.name: i for i in report.items}
    assert "TypeScript" not in items
    assert items["JavaScript"].status is GapStatus.HAS


def test_senior_devops_tops_out_at_advanced(graph, catalog) -> None:
    report = analyze(
        "Senior DevOps engineer", [], graph=graph, catalog=catalog, advisor=FailingAdvisor()
    )
    levels = {i.name: i.required_level for i in report.items}
    assert levels["Linux"] is Level.ADVANCED  # was advanced: stays
    assert levels["Bash"] is Level.ADVANCED  # intermediate + 1
    assert levels["AWS"] is Level.INTERMEDIATE  # beginner + 1
    assert Level.EXPERT not in levels.values()


def test_ai_maps_a_goal_in_another_language_to_a_template(graph, catalog, php_dev) -> None:
    goal = "Quiero ser desarrollador frontend senior"
    advisor = StubAdvisor(GoalSuggestion(in_scope=True, reason="ok", template_id="frontend-react"))
    report = analyze(goal, php_dev, graph=graph, catalog=catalog, advisor=advisor)
    assert report.matched_template == "Frontend React developer"
    assert report.template_by_ai
    assert {"HTML", "CSS", "JavaScript", "React.js"} <= {i.name for i in report.items}
    assert report.seniority == "senior"  # the English word still shifts levels
    assert all(i.required_level is not Level.EXPERT for i in report.items)


def test_an_invented_template_id_is_ignored(graph, catalog, php_dev) -> None:
    advisor = StubAdvisor(GoalSuggestion(in_scope=False, reason="no", template_id="astronaut"))
    report = analyze(
        "Quiero ser astronauta", php_dev, graph=graph, catalog=catalog, advisor=advisor
    )
    assert report.matched_template is None
    assert not report.in_scope


def test_a_rule_match_wins_over_the_ai_template(graph, catalog, php_dev) -> None:
    advisor = StubAdvisor(GoalSuggestion(in_scope=True, reason="ok", template_id="devops"))
    report = analyze(
        "Backend Python developer", php_dev, graph=graph, catalog=catalog, advisor=advisor
    )
    assert report.matched_template == "Backend Python developer"
    assert not report.template_by_ai
