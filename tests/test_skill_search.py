import pytest
from fastapi.testclient import TestClient

from beyond_path.advisor import AdvisorError, GoalSuggestion, SkillMatch
from beyond_path.main import SKILLS_FILE, create_app
from beyond_path.models import AdvisorStatus, GoalTemplate, ProfileSkill
from beyond_path.skill_graph import SkillGraph
from beyond_path.skill_search import rank, search


class FakeAdvisor:
    def __init__(self, match: SkillMatch | None = None) -> None:
        self.match = match
        self.calls = 0

    def suggest(
        self,
        goal: str,
        template: GoalTemplate | None,
        profile: list[ProfileSkill],
        background: object = None,
    ) -> GoalSuggestion:
        raise AdvisorError("not used here")

    def match_skill(self, text: str) -> SkillMatch:
        self.calls += 1
        if self.match is None:
            raise AdvisorError("LLM down")
        return self.match


@pytest.fixture(scope="module")
def graph() -> SkillGraph:
    return SkillGraph.from_file(SKILLS_FILE)


@pytest.mark.parametrize(
    ("query", "first"),
    [
        ("posgre", "PostgreSQL"),
        ("postgres", "PostgreSQL"),
        ("k8s", "Kubernetes"),
        ("JS", "JavaScript"),
        ("pyhton", "Python"),
        ("react", "React.js"),
        ("C#", "C#"),
    ],
)
def test_rank_handles_typos_and_aliases(graph, query, first) -> None:
    assert rank(query, graph)[0].name == first


def test_rank_puts_prefix_before_substring(graph) -> None:
    names = [s.name for s in rank("java", graph)]
    assert names[:2] == ["Java", "JavaScript"]


def test_rank_unknown_skill_returns_nothing(graph) -> None:
    assert rank("Rust", graph) == []


def test_search_without_ai_never_calls_llm(graph) -> None:
    advisor = FakeAdvisor(SkillMatch(skill_id=9, reason="React"))
    result = search("posgre", graph=graph, advisor=advisor)
    assert advisor.calls == 0
    assert result.advisor is AdvisorStatus.SKIPPED
    assert result.matches[0].name == "PostgreSQL"
    assert result.matches[0].parent == "SQL"


def test_ai_match_goes_first(graph) -> None:
    advisor = FakeAdvisor(SkillMatch(skill_id=9, reason="React is the frontend library by Meta."))
    result = search("frontend framework by facebook", graph=graph, advisor=advisor, use_ai=True)
    assert result.advisor is AdvisorStatus.USED
    assert result.matches[0].name == "React.js"
    assert "Meta" in result.note


def test_ai_invented_id_is_ignored(graph) -> None:
    advisor = FakeAdvisor(SkillMatch(skill_id=999_999, reason="Rust"))
    result = search("Rust", graph=graph, advisor=advisor, use_ai=True)
    assert result.matches == []
    assert "custom skill" in result.note


def test_ai_down_falls_back_to_rules(graph) -> None:
    result = search("posgre", graph=graph, advisor=FakeAdvisor(None), use_ai=True)
    assert result.advisor is AdvisorStatus.UNAVAILABLE
    assert result.matches[0].name == "PostgreSQL"
    assert "unavailable" in result.note


def test_search_api() -> None:
    client = TestClient(create_app(advisor=FakeAdvisor(None)))
    body = client.get("/api/skills/search", params={"q": "k8s", "ai": True}).json()
    assert body["matches"][0]["name"] == "Kubernetes"
    assert body["advisor"] == "unavailable"
    assert client.get("/api/skills/search", params={"q": ""}).status_code == 422


def test_index_page_renders_goals() -> None:
    client = TestClient(create_app(advisor=FakeAdvisor(None)))
    page = client.get("/")
    assert page.status_code == 200
    assert "Backend Python developer" in page.text
    assert client.get("/static/app.js").status_code == 200
