"""Learning path from a gap report: order, hours, topics, sessions (see D7).

Rules build a complete path; the LLM only adds tips and marks familiar topics.
"""

import json
import math
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

from pydantic import BaseModel, Field, TypeAdapter

from beyond_path.advisor import AdvisorError, PathTips, SkillAdvisor, StepDraft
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


class TopicTemplate(BaseModel):
    title: str
    weight: float = Field(gt=0, le=1)
    familiar_if: list[int] = []


_topics = TypeAdapter(dict[int, list[TopicTemplate]])

GENERIC_TOPICS = [
    TopicTemplate(title="Basics and setup", weight=0.3),
    TopicTemplate(title="Core concepts", weight=0.4),
    TopicTemplate(title="Hands-on practice project", weight=0.3),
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


def transfer_discount(
    skill_id: int, profile: list[ProfileSkill], total_years: float, graph: SkillGraph
) -> Discount:
    """Fewer hours when the user knows something close (D7: "what to skip")."""
    known = {p.skill_id: p for p in profile if p.skill_id is not None}
    factor, reasons = 0.0, []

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

    if skill_id in LANGUAGE_IDS:
        languages = [p for sid, p in known.items() if sid in LANGUAGE_IDS and sid != skill_id]
        if languages:
            best = max(languages, key=lambda p: (p.level.rank, p.years))
            factor += 0.3
            reasons.append(f"you already program in {best.name}, so the fundamentals carry over")

    if total_years >= 5:
        factor += 0.1
        reasons.append(f"{total_years:g} years of experience")

    factor = min(factor, MAX_DISCOUNT)
    if not reasons:
        return Discount(0.0, None)
    return Discount(factor, f"About {factor:.0%} faster: " + "; ".join(reasons) + ".")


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

    # Steps unchanged since the last path keep their AI tip and familiar topics, so a
    # rebuild (e.g. new minutes per day) never changes hours; only new steps ask the AI.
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

    steps = [d.to_step(minutes_per_day, *tips.get(d.item.skill_id, (None, set()))) for d in drafts]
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
            topics=[t.title for t in self.topics],
        )

    def to_step(self, minutes_per_day: int, tip: str | None, ai_familiar: set[str]) -> PathStep:
        hours = self.base_hours * (1 - self.discount.factor)
        topics = []
        for t in self.topics:
            rule_familiar = bool(self.known_ids & set(t.familiar_if))
            familiar = rule_familiar or t.title in ai_familiar
            topic_hours = hours * t.weight * (FAMILIAR_FACTOR if familiar else 1)
            note = None
            if rule_familiar:
                note = "You know the basics of this already."
            elif familiar:
                note = "AI: you likely know most of this already."
            topics.append(
                Topic(title=t.title, hours=round(topic_hours, 1), familiar=familiar, note=note)
            )
        total = round(sum(t.hours for t in topics), 1)
        return PathStep(
            skill_id=self.item.skill_id,
            name=self.item.name,
            from_level=self.item.current_level,
            to_level=self.item.required_level,
            hours=total,
            sessions=math.ceil(total * 60 / minutes_per_day),
            topics=topics,
            fast_track=self.discount.reason,
            tip=tip,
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
        topics=topics.get(item.skill_id, GENERIC_TOPICS),
        known_ids={p.skill_id for p in profile if p.skill_id is not None},
    )


def _reused_tips(
    previous: LearningPath | None, drafts: list[_Draft]
) -> dict[int, tuple[str, set[str]]]:
    """AI output from the previous path for steps whose skill, levels and topics are unchanged."""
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
        )
        if same:
            ai_familiar = {t.title for t in old.topics if t.note and t.note.startswith("AI:")}
            reused[draft.item.skill_id] = (old.tip, ai_familiar)
    return reused


def _valid_tips(answer: PathTips, drafts: list[_Draft]) -> dict[int, tuple[str, set[str]]]:
    """Keep only tips for our steps and familiar topics that exist in our topic lists."""
    titles = {d.item.skill_id: {t.title for t in d.topics} for d in drafts}
    return {
        tip.skill_id: (tip.tip, set(tip.familiar_topics) & titles[tip.skill_id])
        for tip in answer.steps
        if tip.skill_id in titles
    }
