"""Pydantic models shared by the API, services and the LLM advisor."""

from datetime import date, datetime
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, Field, computed_field, model_validator


class Level(StrEnum):
    BEGINNER = "beginner"
    INTERMEDIATE = "intermediate"
    ADVANCED = "advanced"
    EXPERT = "expert"

    @property
    def rank(self) -> int:
        return list(Level).index(self)

    @classmethod
    def from_rank(cls, rank: int) -> "Level":
        levels = list(cls)
        return levels[max(0, min(rank, len(levels) - 1))]


class ProfileSkill(BaseModel):
    skill_id: int | None = Field(None, description="Id in skills.json; None for custom skills")
    name: str = Field(min_length=1, max_length=60)
    level: Level
    years: float = Field(ge=0, le=40)


class RequiredSkill(BaseModel):
    skill_id: int
    min_level: Level
    why: str | None = Field(None, description="Why the goal needs it, shown to the user")


class GoalTemplate(BaseModel):
    id: str
    title: str
    area: str | None = None
    aliases: list[str] = []
    skills: list[RequiredSkill]


class Source(StrEnum):
    TEMPLATE = "template"
    AI = "ai"
    USER = "user"


class GapStatus(StrEnum):
    HAS = "has"
    LIKELY_KNOWN = "likely_known"
    BELOW_LEVEL = "below_level"
    MISSING = "missing"


class GapItem(BaseModel):
    skill_id: int
    name: str
    required_level: Level
    current_level: Level | None
    status: GapStatus
    source: Source
    note: str | None = Field(None, description="Why the level was inferred, or why AI suggests it")
    in_path: bool = Field(
        False,
        description="Goes into the learning path: required and not known, or added by the user",
    )

    @model_validator(mode="before")
    @classmethod
    def _default_in_path(cls, data: Any) -> Any:
        """Reports saved before `in_path` existed: apply the default rule (required gaps)."""
        if isinstance(data, dict) and "in_path" not in data:
            gap = data.get("status") in (GapStatus.MISSING, GapStatus.BELOW_LEVEL)
            data = {**data, "in_path": gap and data.get("source") != Source.AI}
        return data

    @computed_field
    @property
    def optional(self) -> bool:
        """An AI suggestion the user hasn't added to their path yet."""
        return self.source is Source.AI and not self.in_path


class SkippedSkill(BaseModel):
    """A required skill the user chose to skip; it can be restored."""

    skill_id: int
    name: str
    source: Source

    @computed_field
    @property
    def core(self) -> bool:
        return self.source is Source.TEMPLATE


class AdvisorStatus(StrEnum):
    USED = "used"
    UNAVAILABLE = "unavailable"
    SKIPPED = "skipped"


class GapReport(BaseModel):
    goal: str
    matched_template: str | None
    template_by_ai: bool = Field(False, description="The AI matched the goal to a template")
    area: str | None = None
    seniority: str | None = None
    in_scope: bool
    message: str | None = None
    advisor: AdvisorStatus
    items: list[GapItem] = []
    skipped: list[SkippedSkill] = []

    @property
    def missing(self) -> list[GapItem]:
        return [i for i in self.items if i.status is not GapStatus.HAS]


class SkillOption(BaseModel):
    id: int
    name: str
    parent: str | None


class SkillSearchResult(BaseModel):
    query: str
    matches: list[SkillOption]
    advisor: AdvisorStatus
    note: str | None = None


class Background(BaseModel):
    """Experience beyond single skills; extra context for the LLM (D6)."""

    total_years: float = Field(0, ge=0, le=50)
    experience: str = Field("", max_length=500, description="Short free-text summary")

    @classmethod
    def of(cls, total_years: float, experience: str, skills: list[ProfileSkill]) -> "Background":
        """Total years left empty → the longest single skill's years, a safe lower bound."""
        years = total_years or max((s.years for s in skills), default=0)
        return cls(total_years=years, experience=experience)


class ProfileIn(Background):
    name: str = Field("", max_length=60)
    goal: str = Field("", max_length=200)
    skills: list[ProfileSkill] = Field(default_factory=list, max_length=100)
    added: list[int] = Field(default_factory=list, description="Skill ids the user adds")
    removed: list[int] = Field(default_factory=list, description="Skill ids the user skips")


class Profile(ProfileIn):
    id: str
    updated_at: datetime
    last_report: GapReport | None = None
    last_path: "LearningPath | None" = None


class Topic(BaseModel):
    title: str
    hours: float
    familiar: bool = Field(False, description="Halved: the user likely knows it already")
    note: str | None = None


class Saving(BaseModel):
    """One line of a step's hour calculation, e.g. −8.4 h for 9 years of experience."""

    hours: float
    reason: str


class PathStep(BaseModel):
    skill_id: int
    name: str
    from_level: Level | None
    to_level: Level
    hours: float
    sessions: int
    topics: list[Topic]
    fast_track: str | None = Field(None, description="Why fewer hours than from scratch")
    tip: str | None = Field(None, description="AI tip for this person")
    base_hours: float | None = Field(None, description="Hours for the level jump from scratch")
    savings: list["Saving"] = Field(
        default_factory=list, description="What cut the hours, each in hours (negative adds)"
    )
    rule_hours: float | None = Field(None, description="Hours by rules alone, before the AI")
    ai_hours: float | None = Field(None, description="AI estimate, already kept within limits")
    ai_hours_reason: str | None = None
    project: str | None = Field(None, description="AI idea for the step's practice project")


class PathChanges(BaseModel):
    """What changed since the previous path, and the progress that carried over (D8)."""

    kept: list[str]
    added: list[str]
    removed: list[str]
    carried_topics: int = Field(description="Done topics that still count in the new path")


class LearningPath(BaseModel):
    goal: str
    minutes_per_day: int
    required_hours: float
    required_sessions: int
    finish_date: date = Field(description="Required steps done, one session per day")
    already_known: list[str] = Field(
        description="Skills skipped because the user likely knows them"
    )
    steps: list[PathStep]
    advisor: AdvisorStatus
    created_at: datetime
    changes: PathChanges | None = None


class TopicDone(BaseModel):
    skill_id: int
    topic: str = Field(min_length=1, max_length=200)
    done: bool = True


class TopicProgress(BaseModel):
    title: str
    sessions_done: int = Field(description="Toward the topic; all of them once it's done")
    sessions_total: int
    sessions_logged: int = Field(0, description="Sessions actually logged, ticked or not")
    done: bool
    earlier: bool = Field(False, description="Ticked before this path was built")
    earlier_level: Level | None = Field(
        None, description="Ticked earlier at a lower level than this step needs, so not done"
    )


class StepProgress(BaseModel):
    skill_id: int
    name: str
    done_topics: list[str]
    total_topics: int
    hours_left: float
    done: bool
    topics: list[TopicProgress] = []


class NextUp(BaseModel):
    skill_id: int
    step: str
    topic: str
    hours: float = Field(description="Hours left in this topic")
    sessions: int = Field(description="Sessions left in this topic")
    sessions_done: int = 0
    sessions_total: int = 0


class SessionDone(BaseModel):
    """One study session; without a topic it counts toward the next one up."""

    skill_id: int | None = None
    topic: str | None = Field(None, max_length=200)
    undo: bool = Field(False, description="Take back one session logged by mistake")


class RecentSession(BaseModel):
    skill_id: int
    step: str
    topic: str
    at: datetime


class CatchUp(BaseModel):
    """Behind the date planned when the path was built, and how to get back on it."""

    planned_finish: date
    days_behind: int
    minutes_per_day: int | None = Field(
        description="Daily minutes that keep the planned date; None if it can't be kept"
    )


class ProgressReport(BaseModel):
    percent: int
    hours_done: float
    hours_left: float
    sessions_left: int
    finish_date: date = Field(
        description="From today, one session a day: missed days never pile up"
    )
    steps: list[StepProgress]
    next: NextUp | None
    last_activity: datetime | None
    last_session_at: datetime | None = Field(None, description="Last logged study session")
    recent_sessions: list["RecentSession"] = Field(
        default_factory=list,
        description="Sessions of the last two days on this path; the page counts its own today",
    )
    message: str | None = None
    catch_up: CatchUp | None = None


class OrderCheck(BaseModel):
    """Whether ticking a topic skips an unfinished prerequisite, and the argument (D9)."""

    ok: bool
    prerequisites: list[str] = []
    argument: str | None = None
    advisor: AdvisorStatus = AdvisorStatus.SKIPPED


Profile.model_rebuild()
