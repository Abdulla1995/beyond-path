from datetime import UTC, date, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from beyond_path.advisor import (
    AdvisorError,
    GoalSuggestion,
    PathTips,
    StepDraft,
    StepTip,
    TopicHours,
)
from beyond_path.main import SKILLS_FILE, TOPICS_FILE, create_app
from beyond_path.models import (
    AdvisorStatus,
    Background,
    GapItem,
    GapReport,
    GapStatus,
    LearningPath,
    Level,
    ProfileSkill,
    Source,
)
from beyond_path.planner import build_path, level_hours, load_topics, order_items, transfer_discount
from beyond_path.skill_graph import SkillGraph

PHP, PYTHON, FASTAPI, POSTGRES, MYSQL, GOLANG, REST_API = 1, 75, 430, 14, 5, 52, 377
TODAY = date(2026, 12, 8)


class TipAdvisor:
    def __init__(self, tips: PathTips | None = None) -> None:
        self.tips = tips
        self.seen: list[StepDraft] = []

    def suggest(self, goal, template, profile, background=None) -> GoalSuggestion:
        raise AdvisorError("not used")

    def plan_tips(
        self,
        goal: str,
        steps: list[StepDraft],
        profile: list[ProfileSkill],
        background: Background | None = None,
    ) -> PathTips:
        self.seen = steps
        if self.tips is None:
            raise AdvisorError("LLM down")
        return self.tips


@pytest.fixture(scope="module")
def graph() -> SkillGraph:
    return SkillGraph.from_file(SKILLS_FILE)


@pytest.fixture(scope="module")
def topics():
    return load_topics(TOPICS_FILE)


def php_dev() -> list[ProfileSkill]:
    return [
        ProfileSkill(skill_id=PHP, name="PHP", level=Level.EXPERT, years=6),
        ProfileSkill(skill_id=MYSQL, name="MySQL", level=Level.ADVANCED, years=6),
        ProfileSkill(skill_id=REST_API, name="REST API", level=Level.ADVANCED, years=5),
    ]


def item(
    skill_id: int,
    name: str,
    to: Level,
    *,
    source=Source.TEMPLATE,
    status=GapStatus.MISSING,
    current: Level | None = None,
    in_path: bool | None = None,
) -> GapItem:
    if in_path is None:  # the default gap rule: required gaps are in the path
        in_path = source is not Source.AI and status in (GapStatus.MISSING, GapStatus.BELOW_LEVEL)
    return GapItem(
        skill_id=skill_id,
        name=name,
        required_level=to,
        current_level=current,
        status=status,
        source=source,
        in_path=in_path,
    )


def report(*items: GapItem) -> GapReport:
    return GapReport(
        goal="Backend Python developer",
        matched_template="Backend Python developer",
        in_scope=True,
        advisor=AdvisorStatus.USED,
        items=list(items),
    )


def test_level_hours_add_up_per_jump() -> None:
    assert level_hours(None, Level.BEGINNER) == 20
    assert level_hours(None, Level.ADVANCED) == 140
    assert level_hours(Level.BEGINNER, Level.INTERMEDIATE) == 40


def test_transfer_discount_for_sibling_and_language(graph) -> None:
    postgres = transfer_discount(POSTGRES, php_dev(), 6, graph)
    assert postgres.factor == pytest.approx(0.5)  # sibling MySQL 0.4 + experience 0.1
    assert "MySQL" in postgres.reason
    golang = transfer_discount(GOLANG, php_dev(), 6, graph)
    assert golang.factor == pytest.approx(0.4)  # another language 0.3 + experience 0.1
    assert "PHP" in golang.reason


def test_no_discount_for_a_beginner_without_related_skills(graph) -> None:
    assert transfer_discount(GOLANG, [], 0, graph).reason is None


def test_parents_come_before_children_and_optional_last(graph) -> None:
    items = [
        item(13, "Docker", Level.BEGINNER, source=Source.AI),
        item(FASTAPI, "FastAPI", Level.INTERMEDIATE),
        item(PYTHON, "Python", Level.ADVANCED),
    ]
    assert [i.name for i in order_items(items, graph)] == ["Python", "FastAPI", "Docker"]


def test_path_without_llm_is_complete(graph, topics) -> None:
    path = build_path(
        report(
            item(FASTAPI, "FastAPI", Level.INTERMEDIATE),
            item(PYTHON, "Python", Level.ADVANCED),
            item(REST_API, "REST API", Level.INTERMEDIATE, status=GapStatus.LIKELY_KNOWN),
        ),
        php_dev(),
        graph=graph,
        topics=topics,
        advisor=TipAdvisor(None),
        background=Background(total_years=6),
        today=lambda: TODAY,
    )
    assert path.advisor is AdvisorStatus.UNAVAILABLE
    assert [s.name for s in path.steps] == ["Python", "FastAPI"]
    assert path.already_known == ["REST API"]
    python = path.steps[0]
    assert python.hours == pytest.approx(140 * 0.6)  # language 0.3 + experience 0.1
    assert python.sessions == 252  # 84 h in 20-minute sessions
    fastapi = path.steps[1]
    routes = next(t for t in fastapi.topics if t.title.startswith("Routes"))
    assert routes.familiar  # REST API in profile
    assert path.required_sessions == sum(s.sessions for s in path.steps)
    assert path.finish_date == TODAY + timedelta(days=path.required_sessions)
    assert all(s.tip is None for s in path.steps)


def test_generic_topics_when_skill_has_no_list(graph, topics) -> None:
    path = build_path(
        report(item(19, "Redis", Level.BEGINNER)),
        [],
        graph=graph,
        topics=topics,
        advisor=TipAdvisor(None),
        today=lambda: TODAY,
    )
    assert [t.title for t in path.steps[0].topics] == [
        "Basics and setup",
        "Core concepts",
        "Hands-on practice project",
    ]
    # The project has a fixed 2 h; the other 18 h are shared 3:4. Nothing is a saving.
    assert [t.hours for t in path.steps[0].topics] == [7.7, 10.3, 2]
    assert path.steps[0].hours == 20
    assert path.steps[0].savings == []


def test_ai_tips_and_familiar_topics_are_validated(graph, topics) -> None:
    advisor = TipAdvisor(
        PathTips(
            steps=[
                StepTip(
                    skill_id=GOLANG,
                    tip="Go interfaces are implicit, unlike PHP's implements.",
                    familiar_topics=["Testing and benchmarks with go test", "Made-up topic"],
                ),
                StepTip(skill_id=999, tip="invented step"),
            ]
        )
    )
    path = build_path(
        report(item(GOLANG, "Golang", Level.INTERMEDIATE)),
        php_dev(),
        graph=graph,
        topics=topics,
        advisor=advisor,
        today=lambda: TODAY,
    )
    step = path.steps[0]
    assert step.tip.startswith("Go interfaces")
    familiar = {t.title for t in step.topics if t.familiar}
    assert "Testing and benchmarks with go test" in familiar
    assert "Made-up topic" not in {t.title for t in step.topics}
    assert len(path.steps) == 1
    assert advisor.seen[0].topics[0].title.startswith("Syntax")


def test_minutes_per_day_changes_sessions_not_hours(graph, topics) -> None:
    args = dict(graph=graph, topics=topics, advisor=TipAdvisor(None), today=lambda: TODAY)
    r = report(item(19, "Redis", Level.BEGINNER))
    short = build_path(r, [], minutes_per_day=20, **args)
    long = build_path(r, [], minutes_per_day=60, **args)
    assert short.steps[0].hours == long.steps[0].hours
    assert short.required_sessions == 60
    assert long.required_sessions == 20


def test_ai_recommendations_join_the_path_only_when_added(graph, topics) -> None:
    args = dict(graph=graph, topics=topics, advisor=TipAdvisor(None), today=lambda: TODAY)
    not_added = build_path(report(item(19, "Redis", Level.BEGINNER, source=Source.AI)), [], **args)
    assert not_added.steps == []
    assert not_added.finish_date == TODAY
    added = build_path(
        report(item(19, "Redis", Level.BEGINNER, source=Source.AI, in_path=True)), [], **args
    )
    assert [s.name for s in added.steps] == ["Redis"]
    assert added.required_hours == 20


def test_learn_anyway_plans_likely_known_skill_from_scratch(graph, topics) -> None:
    rest = item(
        REST_API,
        "REST API",
        Level.INTERMEDIATE,
        status=GapStatus.LIKELY_KNOWN,
        current=Level.INTERMEDIATE,
        in_path=True,
    )
    path = build_path(
        report(rest), [], graph=graph, topics=topics, advisor=TipAdvisor(None), today=lambda: TODAY
    )
    assert path.steps[0].hours == 60
    assert path.already_known == []


def test_path_api_needs_analysis_first_then_stores_path() -> None:
    client = TestClient(create_app(advisor=TipAdvisor(None)))
    profile = {
        "goal": "Backend Python developer",
        "total_years": 6,
        "skills": [{"skill_id": PHP, "name": "PHP", "level": "expert", "years": 6}],
    }
    profile_id = client.post("/api/profiles", json=profile).json()["id"]
    assert client.post(f"/api/profiles/{profile_id}/path").status_code == 409

    client.post(f"/api/profiles/{profile_id}/analysis")
    path = client.post(f"/api/profiles/{profile_id}/path", params={"minutes_per_day": 30}).json()
    assert path["minutes_per_day"] == 30
    assert path["steps"][0]["name"] == "Python"
    assert client.get(f"/api/profiles/{profile_id}").json()["last_path"] == path


def test_topics_reference_graph_skills(graph, topics) -> None:
    ids = set(topics) | {i for ts in topics.values() for t in ts for i in t.familiar_if}
    assert ids <= graph.skills.keys()
    for skill_id, ts in topics.items():
        assert sum(t.weight for t in ts) == pytest.approx(1), skill_id


class CountingTips(TipAdvisor):
    def __init__(self, tips: PathTips) -> None:
        super().__init__(tips)
        self.asked: list[list[str]] = []

    def plan_tips(self, goal, steps, profile, background=None) -> PathTips:
        self.asked.append([s.name for s in steps])
        return super().plan_tips(goal, steps, profile, background)


def test_rebuild_reuses_ai_output_so_hours_stay_the_same(graph, topics) -> None:
    advisor = CountingTips(
        PathTips(
            steps=[
                StepTip(
                    skill_id=GOLANG,
                    tip="Implicit interfaces.",
                    familiar_topics=["Testing and benchmarks with go test"],
                ),
            ]
        )
    )
    args = dict(graph=graph, topics=topics, advisor=advisor, today=lambda: TODAY)
    r = report(item(GOLANG, "Golang", Level.INTERMEDIATE))
    first = build_path(r, php_dev(), minutes_per_day=20, **args)

    advisor.tips = PathTips(steps=[StepTip(skill_id=GOLANG, tip="Different.", familiar_topics=[])])
    rebuilt = build_path(r, php_dev(), minutes_per_day=75, previous=first, **args)
    assert advisor.asked == [["Golang"]]  # no second AI call
    assert rebuilt.required_hours == first.required_hours
    assert rebuilt.steps[0].tip == "Implicit interfaces."
    assert rebuilt.required_sessions < first.required_sessions


def test_rebuild_asks_the_ai_only_for_new_steps(graph, topics) -> None:
    advisor = CountingTips(PathTips(steps=[StepTip(skill_id=GOLANG, tip="Go tip.")]))
    args = dict(graph=graph, topics=topics, advisor=advisor, today=lambda: TODAY)
    first = build_path(report(item(GOLANG, "Golang", Level.INTERMEDIATE)), php_dev(), **args)
    advisor.tips = PathTips(steps=[StepTip(skill_id=13, tip="Docker tip.")])
    rebuilt = build_path(
        report(item(GOLANG, "Golang", Level.INTERMEDIATE), item(13, "Docker", Level.BEGINNER)),
        php_dev(),
        previous=first,
        **args,
    )
    assert advisor.asked == [["Golang"], ["Docker"]]
    assert [s.tip for s in rebuilt.steps] == ["Go tip.", "Docker tip."]


def test_a_changed_level_asks_the_ai_again(graph, topics) -> None:
    advisor = CountingTips(PathTips(steps=[StepTip(skill_id=GOLANG, tip="Go tip.")]))
    args = dict(graph=graph, topics=topics, advisor=advisor, today=lambda: TODAY)
    first = build_path(report(item(GOLANG, "Golang", Level.INTERMEDIATE)), php_dev(), **args)
    build_path(report(item(GOLANG, "Golang", Level.ADVANCED)), php_dev(), previous=first, **args)
    assert len(advisor.asked) == 2


def test_step_explains_its_hours(graph, topics) -> None:
    path = build_path(
        report(item(PYTHON, "Python", Level.ADVANCED)),
        php_dev(),
        graph=graph,
        topics=topics,
        advisor=TipAdvisor(None),
        background=Background(total_years=9),
        today=lambda: TODAY,
    )
    step = path.steps[0]
    assert step.base_hours == 140
    reasons = {s.reason: s.hours for s in step.savings}
    assert reasons == {"programming fundamentals from PHP": 42.0, "9 years of experience": 14.0}
    assert step.base_hours - sum(reasons.values()) == pytest.approx(step.hours)


def test_capped_discount_parts_still_add_up(graph, topics) -> None:
    # Node.js is a sibling of TypeScript (both under JavaScript) and PHP is another
    # language: 40% + 30% + 10% for experience = 80%, capped at 60%.
    profile = [*php_dev(), ProfileSkill(skill_id=33, name="Node.js", level=Level.ADVANCED, years=4)]
    path = build_path(
        report(item(26, "TypeScript", Level.INTERMEDIATE)),
        profile,
        graph=graph,
        topics=topics,
        advisor=TipAdvisor(None),
        background=Background(total_years=9),
        today=lambda: TODAY,
    )
    step = path.steps[0]
    discount = sum(s.hours for s in step.savings if s.reason != "topics you likely know already")
    assert discount == pytest.approx(step.base_hours * 0.6, abs=0.2)  # capped at 60%


def test_empty_total_years_falls_back_to_longest_skill() -> None:
    skills = [
        ProfileSkill(skill_id=PHP, name="PHP", level=Level.EXPERT, years=7),
        ProfileSkill(skill_id=MYSQL, name="MySQL", level=Level.ADVANCED, years=2),
    ]
    assert Background.of(0, "", skills).total_years == 7
    assert Background.of(12, "", skills).total_years == 12
    assert Background.of(0, "", []).total_years == 0


def test_experience_discount_grows_with_years(graph) -> None:
    assert transfer_discount(GOLANG, [], 4, graph).factor == 0
    assert transfer_discount(GOLANG, [], 6, graph).factor == pytest.approx(0.1)
    assert transfer_discount(GOLANG, [], 15, graph).factor == pytest.approx(0.15)


def golang_path(graph, topics, ai_hours: float | None, years: float, previous=None, advisor=None):
    """Go path where the AI asks for ai_hours in total, spread evenly over Go's topics."""
    titles = [t.title for t in topics[GOLANG]]
    per_topic = (
        []
        if ai_hours is None
        else [TopicHours(title=title, hours=ai_hours / len(titles)) for title in titles]
    )
    advisor = advisor or TipAdvisor(
        PathTips(
            steps=[
                StepTip(
                    skill_id=GOLANG, tip="Goroutines.", topic_hours=per_topic, hours_reason="why"
                )
            ]
        )
    )
    return build_path(
        report(item(GOLANG, "Go", Level.INTERMEDIATE)),
        [],
        graph=graph,
        topics=topics,
        advisor=advisor,
        background=Background(total_years=years),
        previous=previous,
        today=lambda: TODAY,
    ).steps[0]


def test_ai_hours_replace_rule_hours_and_explain_why(graph, topics) -> None:
    step = golang_path(graph, topics, 40, years=6)
    assert step.rule_hours == 54  # 60 h from scratch − 10% for 6 years
    assert step.hours == pytest.approx(40, abs=0.2)
    assert step.savings[-1].reason == "AI: why"
    assert step.savings[-1].hours == pytest.approx(14, abs=0.2)


def test_ai_can_never_make_an_experienced_person_slower(graph, topics) -> None:
    assert golang_path(graph, topics, 500, years=6).hours == pytest.approx(54, abs=0.2)
    assert golang_path(graph, topics, 1, years=6).hours == pytest.approx(54 * 0.4, abs=0.2)


def test_ai_may_add_hours_for_a_newcomer_within_limits(graph, topics) -> None:
    step = golang_path(graph, topics, 500, years=1)
    assert step.hours == pytest.approx(60 * 1.4, abs=0.2)
    assert step.savings[-1].hours < 0  # shown as added hours


def test_rule_hours_when_the_ai_is_down_or_gives_no_estimate(graph, topics) -> None:
    assert golang_path(graph, topics, None, years=6, advisor=TipAdvisor(None)).hours == 54
    assert golang_path(graph, topics, None, years=6).hours == 54


def test_rebuild_reuses_ai_hours_until_rule_hours_change(graph, topics) -> None:
    first = golang_path(graph, topics, 40, years=6)
    old = LearningPath(
        goal="g",
        minutes_per_day=60,
        required_hours=first.hours,
        required_sessions=first.sessions,
        finish_date=TODAY,
        already_known=[],
        steps=[first],
        advisor=AdvisorStatus.USED,
        created_at=datetime.now(UTC),
    )
    down = TipAdvisor(None)
    assert (
        golang_path(graph, topics, None, years=6, previous=old, advisor=down).hours == first.hours
    )
    assert down.seen == []  # not asked at all
    asked = TipAdvisor(None)
    golang_path(graph, topics, None, years=12, previous=old, advisor=asked)
    assert asked.seen  # more experience → new rule hours → ask again


def test_experienced_people_spend_less_on_setup_more_on_practice(graph, topics) -> None:
    newcomer = golang_path(graph, topics, None, years=1)  # Go has its own topic list
    assert newcomer.topics[0].title == "Syntax, types and the toolchain (go run, go fmt)"

    def generic(years: float) -> list[float]:
        path = build_path(
            report(item(21, "HTML", Level.INTERMEDIATE)),
            [],
            graph=graph,
            topics=topics,
            advisor=TipAdvisor(None),
            background=Background(total_years=years),
            today=lambda: TODAY,
        )
        return [t.hours for t in path.steps[0].topics]

    assert generic(1) == [24, 32, 4]  # fixed 4 h project, the other 56 h split 3:4
    assert generic(7) == [16.8, 33.6, 4]  # 56 h − 10% for experience, split 1:2


def test_ai_sets_each_topic_and_names_the_project(graph, topics) -> None:
    hours = {"Basics and setup": 8, "Core concepts": 14, "Hands-on practice project": 3}
    advisor = TipAdvisor(
        PathTips(
            steps=[
                StepTip(
                    skill_id=21,
                    tip="Like Thymeleaf, by hand.",
                    topic_hours=[TopicHours(title=t, hours=h) for t, h in hours.items()],
                    hours_reason="markup is small",
                    project="A landing page for one of your Spring APIs.",
                )
            ]
        )
    )
    path = build_path(
        report(item(21, "HTML", Level.INTERMEDIATE)),
        [],
        graph=graph,
        topics=topics,
        advisor=advisor,
        background=Background(total_years=7),
        today=lambda: TODAY,
    )
    step = path.steps[0]
    assert [t.hours for t in step.topics] == [8, 14, 3]
    assert step.project == "A landing page for one of your Spring APIs."
    assert step.rule_hours == 54.4  # 56 h − 10% for experience, plus the 4 h project
    assert step.savings[-1].reason == "AI: markup is small"
