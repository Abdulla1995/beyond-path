"""Learning path from a gap report: order, hours, topics, sessions (see D7).

Rules build a complete path; the LLM only adds tips and marks familiar topics.
"""

import json
import math
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

from pydantic import BaseModel, Field, TypeAdapter

from beyond_path.advisor import AdvisorError, PathTips, SkillAdvisor, StepDraft, TopicDraft
from beyond_path.models import (
    AdvisorStatus,
    Background,
    GapItem,
    GapReport,
    GapStatus,
    LearningPath,
    Level,
    PathStep,
    ProfileSkill,
    Saving,
    Source,
    Topic,
)
from beyond_path.skill_graph import SkillGraph

# Hours to reach each level from the one below (beginner from scratch).
LEVEL_HOURS = {
    Level.BEGINNER: 20,
    Level.INTERMEDIATE: 40,
    Level.ADVANCED: 80,
    Level.EXPERT: 160,
}

# General-purpose languages: knowing one makes the next one faster.
LANGUAGE_IDS = frozenset({1, 7, 26, 52, 56, 75, 90, 91, 124, 186})

MAX_DISCOUNT = 0.6
FAMILIAR_FACTOR = 0.5

# A skilled engineer learns a new stack faster than someone new to the field: from this
# many years they get an experience discount, AI limits that only lower hours, and a
# generic step weighted toward practice instead of setup.
EXPERIENCED_YEARS = 5

# Years of experience → share of hours removed.
EXPERIENCE_DISCOUNT = ((10, 0.15), (EXPERIENCED_YEARS, 0.1))

# The AI's hours for a step are kept within this share of the rule hours (D10). Experienced
# people may only get fewer hours: the AI can never make a senior slower than the rules.
AI_HOURS_RANGE = (0.6, 1.4)
AI_HOURS_RANGE_EXPERIENCED = (0.4, 1.0)

# Without the AI, a generic practice project has a fixed size by target level: a small
# page or app takes the same few hours however long the rest of the step is.
PROJECT_TITLE = "Hands-on practice project"
PROJECT_HOURS = {
    Level.BEGINNER: 2,
    Level.INTERMEDIATE: 4,
    Level.ADVANCED: 8,
    Level.EXPERT: 12,
}


class TopicTemplate(BaseModel):
    title: str
    weight: float = Field(gt=0, le=1)
    familiar_if: list[int] = []


_topics = TypeAdapter(dict[int, list[TopicTemplate]])

GENERIC_TOPICS = [
    TopicTemplate(title="Basics and setup", weight=0.3),
    TopicTemplate(title="Core concepts", weight=0.4),
    TopicTemplate(title=PROJECT_TITLE, weight=0.3),
]

# Same titles, so progress carries over; setup is quick for someone who has done it often.
GENERIC_TOPICS_EXPERIENCED = [
    TopicTemplate(title="Basics and setup", weight=0.2),
    TopicTemplate(title="Core concepts", weight=0.4),
    TopicTemplate(title=PROJECT_TITLE, weight=0.4),
]


def load_topics(path: Path) -> dict[int, list[TopicTemplate]]:
    return _topics.validate_python(json.loads(path.read_text(encoding="utf-8")))


def level_hours(start: Level | None, target: Level) -> int:
    first = start.rank + 1 if start else 0
    return sum(LEVEL_HOURS[Level.from_rank(r)] for r in range(first, target.rank + 1))


@dataclass(frozen=True, slots=True)
class Discount:
    factor: float  # share of hours removed, 0..MAX_DISCOUNT
    reason: str | None
    parts: tuple[tuple[float, str], ...] = ()  # (share, why), scaled to sum to factor


def transfer_discount(
    skill_id: int, profile: list[ProfileSkill], total_years: float, graph: SkillGraph
) -> Discount:
    """Fewer hours when the user knows something close (D7: "what to skip")."""
    known = {p.skill_id: p for p in profile if p.skill_id is not None}
    factor, reasons, parts = 0.0, [], []

    parent = graph.get(skill_id).parent_id
    siblings = [
        p
        for sid, p in known.items()
        if sid != skill_id and parent and graph.get(sid).parent_id == parent
    ]
    if siblings and parent in graph.skills:
        factor += 0.4
        reasons.append(
            f"you know {siblings[0].name}, which shares the {graph.get(parent).name} basics"
        )
        parts.append((0.4, f"you know {siblings[0].name} ({graph.get(parent).name} basics)"))

    if skill_id in LANGUAGE_IDS:
        languages = [p for sid, p in known.items() if sid in LANGUAGE_IDS and sid != skill_id]
        if languages:
            best = max(languages, key=lambda p: (p.level.rank, p.years))
            factor += 0.3
            reasons.append(f"you already program in {best.name}, so the fundamentals carry over")
            parts.append((0.3, f"programming fundamentals from {best.name}"))

    if share := next((d for years, d in EXPERIENCE_DISCOUNT if total_years >= years), 0.0):
        factor += share
        reasons.append(f"{total_years:g} years of experience")
        parts.append((share, f"{total_years:g} years of experience"))

    if not reasons:
        return Discount(0.0, None)
    capped = min(factor, MAX_DISCOUNT)
    scale = capped / factor  # keep the parts adding up to the capped total
    return Discount(
        capped,
        f"About {capped:.0%} faster: " + "; ".join(reasons) + ".",
        tuple((share * scale, why) for share, why in parts),
    )


def order_items(items: list[GapItem], graph: SkillGraph) -> list[GapItem]:
    """Required before user-chosen extras; within each, parents before their children."""

    def depth(item: GapItem) -> int:
        ids = {i.skill_id for i in items}
        return sum(1 for a in graph.ancestors(item.skill_id) if a.id in ids)

    indexed = list(enumerate(items))
    indexed.sort(key=lambda pair: (pair[1].source is Source.AI, depth(pair[1]), pair[0]))
    return [item for _, item in indexed]


def build_path(
    report: GapReport,
    profile: list[ProfileSkill],
    *,
    graph: SkillGraph,
    topics: dict[int, list[TopicTemplate]],
    advisor: SkillAdvisor,
    background: Background | None = None,
    minutes_per_day: int = 20,
    previous: LearningPath | None = None,
    today: Callable[[], date] = lambda: datetime.now(UTC).date(),
) -> LearningPath:
    background = background or Background()
    todo = [i for i in report.items if i.in_path]
    already_known = [
        i.name for i in report.items if i.status is GapStatus.LIKELY_KNOWN and not i.in_path
    ]
    ordered = order_items(todo, graph)

    drafts = [_draft(item, profile, background, graph, topics) for item in ordered]

    # Steps unchanged since the last path keep their AI tip, familiar topics and hours, so
    # a rebuild (e.g. new minutes per day) never changes hours; only new steps ask the AI.
    tips = _reused_tips(previous, drafts)
    to_ask = [d for d in drafts if d.item.skill_id not in tips]
    advisor_status = AdvisorStatus.USED if tips else AdvisorStatus.SKIPPED
    if to_ask:
        try:
            answer = advisor.plan_tips(
                report.goal, [d.for_advisor() for d in to_ask], profile, background
            )
            tips |= _valid_tips(answer, to_ask)
            advisor_status = AdvisorStatus.USED
        except AdvisorError:
            advisor_status = AdvisorStatus.UNAVAILABLE

    experienced = background.total_years >= EXPERIENCED_YEARS
    limits = AI_HOURS_RANGE_EXPERIENCED if experienced else AI_HOURS_RANGE
    steps = [d.to_step(minutes_per_day, tips.get(d.item.skill_id), limits) for d in drafts]
    required_sessions = sum(s.sessions for s in steps)
    return LearningPath(
        goal=report.goal,
        minutes_per_day=minutes_per_day,
        required_hours=round(sum(s.hours for s in steps), 1),
        required_sessions=required_sessions,
        finish_date=today() + timedelta(days=required_sessions),
        already_known=already_known,
        steps=steps,
        advisor=advisor_status,
        created_at=datetime.now(UTC),
    )


@dataclass(frozen=True, slots=True)
class _Advice:
    """The AI's part of a step: a tip, familiar topics, hours per topic, a project idea."""

    tip: str
    familiar: frozenset[str] = frozenset()
    topic_hours: dict[str, float] = field(default_factory=dict)
    hours_reason: str | None = None
    project: str | None = None


@dataclass(slots=True)
class _Draft:
    item: GapItem
    base_hours: float
    discount: Discount
    topics: list[TopicTemplate]
    known_ids: set[int]

    def for_advisor(self) -> StepDraft:
        return StepDraft(
            skill_id=self.item.skill_id,
            name=self.item.name,
            from_level=self.item.current_level,
            to_level=self.item.required_level,
            topics=[
                TopicDraft(title=t.title, rule_hours=round(h, 1))
                for t, h in zip(self.topics, self._rule_topics(), strict=True)
            ],
            rule_hours=self.rule_hours(),
        )

    def _rule_familiar(self, topic: TopicTemplate) -> bool:
        return bool(self.known_ids & set(topic.familiar_if))

    def _project_hours(self) -> float:
        """A generic step's practice project has a fixed size, part of the hours from scratch."""
        if all(t.title != PROJECT_TITLE for t in self.topics):
            return 0.0
        return min(PROJECT_HOURS[self.item.required_level], self.base_hours)

    def _learning_hours(self) -> float:
        """Hours from scratch outside the fixed project: what the user's knowledge can cut."""
        return self.base_hours - self._project_hours()

    def _rule_topics(self, ai_familiar: frozenset[str] = frozenset()) -> list[float]:
        """Hours per topic: the project keeps its size, the rest is shared by weight."""
        hours = self._learning_hours() * (1 - self.discount.factor)
        learning = [t for t in self.topics if t.title != PROJECT_TITLE]
        weights = sum(t.weight for t in learning)
        result = []
        for t in self.topics:
            if t.title == PROJECT_TITLE:
                result.append(self._project_hours())
                continue
            familiar = self._rule_familiar(t) or t.title in ai_familiar
            result.append(hours * t.weight / weights * (FAMILIAR_FACTOR if familiar else 1))
        return result

    def rule_hours(self) -> float:
        """Hours by rules alone: transfer discounts and topics the profile covers."""
        return round(sum(self._rule_topics()), 1)

    def to_step(
        self, minutes_per_day: int, advice: _Advice | None, limits: tuple[float, float]
    ) -> PathStep:
        advice = advice or _Advice(tip="")
        rule = self._rule_topics()
        rule_total = self.rule_hours()

        ai_total = None
        if advice.topic_hours and rule_total > 0:
            # The AI sets each topic; missing topics keep their rule hours. The step total
            # is then kept within limits, scaling every topic by the same factor.
            asked = [
                advice.topic_hours.get(t.title, h) for t, h in zip(self.topics, rule, strict=True)
            ]
            low, high = limits
            ai_total = min(max(sum(asked), rule_total * low), rule_total * high)
            planned = [h * ai_total / sum(asked) for h in asked] if sum(asked) else []
        else:
            # Tips without hours (or no AI): rules, with the AI's familiar topics halved.
            planned = self._rule_topics(advice.familiar)
        if not planned:
            planned, ai_total = rule, None

        topics = []
        for t, topic_hours in zip(self.topics, planned, strict=True):
            rule_familiar = self._rule_familiar(t)
            familiar = rule_familiar or t.title in advice.familiar
            note = None
            if rule_familiar:
                note = "You know the basics of this already."
            elif familiar:
                note = "AI: you likely know most of this already."
            topics.append(
                Topic(title=t.title, hours=round(topic_hours, 1), familiar=familiar, note=note)
            )
        total = round(sum(t.hours for t in topics), 1)

        # Only what the user's knowledge (or the AI) changes is listed; the project's size
        # is part of the hours from scratch, not a saving.
        learning = self._learning_hours()
        savings = [
            Saving(hours=round(learning * share, 1), reason=why)
            for share, why in self.discount.parts
        ]
        discounted = learning * (1 - self.discount.factor) + self._project_hours()
        if (covered := round(discounted - rule_total, 1)) > 0:
            savings.append(Saving(hours=covered, reason="topics you know the basics of"))
        if change := round(rule_total - total, 1):
            reason = (
                f"AI: {advice.hours_reason or 'estimate for you'}"
                if ai_total is not None
                else "AI: topics you likely know already"
            )
            savings.append(Saving(hours=change, reason=reason))
        return PathStep(
            skill_id=self.item.skill_id,
            name=self.item.name,
            from_level=self.item.current_level,
            to_level=self.item.required_level,
            hours=total,
            sessions=math.ceil(total * 60 / minutes_per_day),
            topics=topics,
            fast_track=self.discount.reason,
            tip=advice.tip or None,
            base_hours=self.base_hours,
            savings=savings,
            rule_hours=rule_total,
            ai_hours=total if ai_total is not None else None,
            ai_hours_reason=advice.hours_reason if ai_total is not None else None,
            project=advice.project,
        )


def _draft(
    item: GapItem,
    profile: list[ProfileSkill],
    background: Background,
    graph: SkillGraph,
    topics: dict[int, list[TopicTemplate]],
) -> _Draft:
    # "Learn it anyway" on a likely-known skill: plan it from scratch, not from the guess.
    start = None if item.status is GapStatus.LIKELY_KNOWN else item.current_level
    return _Draft(
        item=item,
        base_hours=level_hours(start, item.required_level),
        discount=transfer_discount(item.skill_id, profile, background.total_years, graph),
        topics=topics.get(item.skill_id, _generic_topics(background)),
        known_ids={p.skill_id for p in profile if p.skill_id is not None},
    )


def _generic_topics(background: Background) -> list[TopicTemplate]:
    if background.total_years >= EXPERIENCED_YEARS:
        return GENERIC_TOPICS_EXPERIENCED
    return GENERIC_TOPICS


def _reused_tips(previous: LearningPath | None, drafts: list[_Draft]) -> dict[int, _Advice]:
    """AI output from the previous path for steps whose skill, levels, topics and rule hours
    are unchanged."""
    if previous is None:
        return {}
    before = {step.skill_id: step for step in previous.steps}
    reused = {}
    for draft in drafts:
        old = before.get(draft.item.skill_id)
        same = (
            old is not None
            and old.tip is not None  # the AI answered last time
            and old.from_level == draft.item.current_level
            and old.to_level == draft.item.required_level
            and [t.title for t in old.topics] == [t.title for t in draft.topics]
            # The AI's hours were judged against the old rule hours; ask again if they moved
            # (paths from before AI hours have none, so they get an estimate too).
            and old.rule_hours == draft.rule_hours()
        )
        if same:
            by_rules = {t.title for t in draft.topics if draft._rule_familiar(t)}
            reused[draft.item.skill_id] = _Advice(
                tip=old.tip,
                familiar=frozenset(t.title for t in old.topics if t.familiar) - by_rules,
                topic_hours={t.title: t.hours for t in old.topics} if old.ai_hours else {},
                hours_reason=old.ai_hours_reason,
                project=old.project,
            )
    return reused


def _valid_tips(answer: PathTips, drafts: list[_Draft]) -> dict[int, _Advice]:
    """Keep only tips for our steps and familiar topics that exist in our topic lists.

    Hours are limited later, in to_step, so a reused estimate gets the same check."""
    titles = {d.item.skill_id: {t.title for t in d.topics} for d in drafts}
    return {
        tip.skill_id: _Advice(
            tip=tip.tip,
            familiar=frozenset(tip.familiar_topics) & titles[tip.skill_id],
            topic_hours={
                t.title: t.hours
                for t in tip.topic_hours
                if t.title in titles[tip.skill_id] and t.hours >= 0
            },
            hours_reason=tip.hours_reason,
            project=tip.project,
        )
        for tip in answer.steps
        if tip.skill_id in titles
    }
