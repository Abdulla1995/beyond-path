"""Pydantic models shared by the API, services and the LLM advisor."""

from enum import StrEnum

from pydantic import BaseModel, Field


class Level(StrEnum):
    BEGINNER = "beginner"
    INTERMEDIATE = "intermediate"
    ADVANCED = "advanced"
    EXPERT = "expert"

    @property
    def rank(self) -> int:
        return list(Level).index(self)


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
    aliases: list[str] = []
    skills: list[RequiredSkill]


class Source(StrEnum):
    TEMPLATE = "template"
    AI = "ai"
    USER = "user"


class GapStatus(StrEnum):
    HAS = "has"
    BELOW_LEVEL = "below_level"
    MISSING = "missing"


class GapItem(BaseModel):
    skill_id: int
    name: str
    required_level: Level
    current_level: Level | None
    status: GapStatus
    source: Source


class AdvisorStatus(StrEnum):
    USED = "used"
    UNAVAILABLE = "unavailable"


class GapReport(BaseModel):
    goal: str
    matched_template: str | None
    in_scope: bool
    message: str | None = None
    advisor: AdvisorStatus
    items: list[GapItem] = []

    @property
    def missing(self) -> list[GapItem]:
        return [i for i in self.items if i.status is not GapStatus.HAS]
