"""Pydantic models shared by the API, services and the LLM advisor."""

from datetime import datetime
from enum import StrEnum

from pydantic import BaseModel, Field, computed_field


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

    @computed_field
    @property
    def optional(self) -> bool:
        """AI suggestions are recommendations; the goal's own skills are required."""
        return self.source is Source.AI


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
