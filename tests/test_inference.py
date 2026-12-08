import pytest
from fastapi.testclient import TestClient

from beyond_path.advisor import AdvisorError, GoalSuggestion, LikelyKnown
from beyond_path.gap import analyze
from beyond_path.goals import GoalCatalog
from beyond_path.inference import infer_known, load_rules
from beyond_path.main import GOALS_FILE, RULES_FILE, SKILLS_FILE, create_app
from beyond_path.models import GapStatus, GoalTemplate, Level, ProfileSkill
from beyond_path.skill_graph import SkillGraph

PHP, LARAVEL, REST_API, GIT, SQL, POSTGRES, DOCKER = 1, 4, 377, 233, 92, 14, 13


class FailingAdvisor:
    def suggest(
        self,
        goal: str,
        template: GoalTemplate | None,
        profile: list[ProfileSkill],
        background: object = None,
    ) -> GoalSuggestion:
        raise AdvisorError("LLM down")


class LikelyAdvisor:
    def __init__(self, *likely: LikelyKnown) -> None:
        self.likely = list(likely)

    def suggest(
        self,
        goal: str,
        template: GoalTemplate | None,
        profile: list[ProfileSkill],
        background: object = None,
    ) -> GoalSuggestion:
        return GoalSuggestion(in_scope=True, reason="ok", likely_known=self.likely)


@pytest.fixture(scope="module")
def graph() -> SkillGraph:
    return SkillGraph.from_file(SKILLS_FILE)


@pytest.fixture(scope="module")
def catalog() -> GoalCatalog:
    return GoalCatalog.from_file(GOALS_FILE)


@pytest.fixture(scope="module")
def rules():
    return load_rules(RULES_FILE)


def php(level: Level = Level.ADVANCED, years: float = 5) -> ProfileSkill:
    return ProfileSkill(skill_id=PHP, name="PHP", level=level, years=years)


def test_experienced_php_dev_likely_knows_rest_api_and_git(graph, rules) -> None:
    inferred = infer_known([php()], graph, rules)
    assert inferred[REST_API].level is Level.INTERMEDIATE
    assert inferred[GIT].level is Level.INTERMEDIATE
    assert "5 years" in inferred[REST_API].reason


def test_junior_gets_no_transfer_rules(graph, rules) -> None:
    assert REST_API not in infer_known([php(Level.BEGINNER, 0.5)], graph, rules)


def test_child_skill_implies_parent_at_the_same_level(graph, rules) -> None:
    laravel = ProfileSkill(skill_id=LARAVEL, name="Laravel", level=Level.ADVANCED, years=3)
    inferred = infer_known([laravel], graph, rules)
    assert inferred[PHP].level is Level.ADVANCED
    assert "Laravel" in inferred[PHP].reason


def test_node_developer_likely_knows_javascript_at_the_same_level(graph, rules) -> None:
    node = ProfileSkill(skill_id=33, name="Node.js", level=Level.INTERMEDIATE, years=2)
    assert infer_known([node], graph, rules)[7].level is Level.INTERMEDIATE


def test_entered_skills_are_never_inferred(graph, rules) -> None:
    git = ProfileSkill(skill_id=GIT, name="Git", level=Level.BEGINNER, years=1)
    assert GIT not in infer_known([php(), git], graph, rules)


def test_gap_marks_likely_known_without_llm(graph, catalog, rules) -> None:
    report = analyze(
        "Mobile Flutter developer",
        [php()],
        graph=graph,
        catalog=catalog,
        advisor=FailingAdvisor(),
        rules=rules,
    )
    items = {i.name: i for i in report.items}
    assert items["REST API"].status is GapStatus.LIKELY_KNOWN
    assert items["REST API"].note
    assert items["Git"].status is GapStatus.LIKELY_KNOWN
    assert items["Dart"].status is GapStatus.MISSING


def test_inferred_level_below_requirement_is_level_up(graph, catalog, rules) -> None:
    # Data engineer needs SQL at advanced; for a PHP dev it is only inferred as beginner.
    report = analyze(
        "Data engineer",
        [php()],
        graph=graph,
        catalog=catalog,
        advisor=FailingAdvisor(),
        rules=rules,
    )
    sql = next(i for i in report.items if i.skill_id == SQL)
    assert sql.status is GapStatus.BELOW_LEVEL
    assert sql.current_level is Level.BEGINNER


def test_llm_adds_likely_known_but_invented_ids_dropped(graph, catalog, rules) -> None:
    advisor = LikelyAdvisor(
        LikelyKnown(
            skill_id=DOCKER, level=Level.INTERMEDIATE, reason="Ships PHP apps in containers"
        ),
        LikelyKnown(skill_id=999_999, level=Level.EXPERT, reason="invented"),
    )
    report = analyze(
        "Backend Python developer",
        [php()],
        graph=graph,
        catalog=catalog,
        advisor=advisor,
        rules=rules,
    )
    docker = next(i for i in report.items if i.skill_id == DOCKER)
    assert docker.status is GapStatus.LIKELY_KNOWN
    assert docker.note.startswith("AI:")
    assert 999_999 not in {i.skill_id for i in report.items}


def test_rules_only_reference_graph_skills(graph, rules) -> None:
    ids = {i for r in rules for i in (*r.when_any, *(s.skill_id for s in r.implies))}
    assert ids <= graph.skills.keys()


def test_gap_api_returns_note() -> None:
    client = TestClient(create_app(advisor=FailingAdvisor()))
    body = client.post(
        "/api/gap-analysis",
        json={
            "goal": "Mobile Flutter developer",
            "skills": [{"skill_id": PHP, "name": "PHP", "level": "advanced", "years": 5}],
        },
    ).json()
    rest = next(i for i in body["items"] if i["name"] == "REST API")
    assert rest["status"] == "likely_known"
    assert "PHP" in rest["note"]


def test_rules_never_imply_areas(graph, rules) -> None:
    assert not [i.skill_id for r in rules for i in r.implies if graph.is_area(i.skill_id)]


def test_parent_area_is_not_inferred(graph, rules) -> None:
    k8s = ProfileSkill(skill_id=88, name="Kubernetes", level=Level.ADVANCED, years=3)
    assert 177 not in infer_known([k8s], graph, rules)
