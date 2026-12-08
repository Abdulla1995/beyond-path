"""Skills a user likely knows but didn't enter (see D4).

Two rule-based sources, so this works without the LLM:
- the graph: knowing a child skill implies its parent at the same level;
- transfer rules: experience in an area implies its everyday tools.
"""

from dataclasses import dataclass
from pathlib import Path

from pydantic import BaseModel, TypeAdapter

from beyond_path.models import Level, ProfileSkill
from beyond_path.skill_graph import SkillGraph


class ImpliedSkill(BaseModel):
    skill_id: int
    level: Level


class TransferRule(BaseModel):
    id: str
    label: str
    when_any: list[int]
    min_level: Level
    min_years: float
    implies: list[ImpliedSkill]


_rules = TypeAdapter(list[TransferRule])


def load_rules(path: Path) -> list[TransferRule]:
    return _rules.validate_json(path.read_bytes())


@dataclass(frozen=True, slots=True)
class Inferred:
    level: Level
    reason: str


def infer_known(
    profile: list[ProfileSkill], graph: SkillGraph, rules: list[TransferRule]
) -> dict[int, Inferred]:
    """Skill id → likely level, for skills not already in the profile."""
    known = {p.skill_id for p in profile if p.skill_id is not None}
    inferred: dict[int, Inferred] = {}

    def offer(skill_id: int, candidate: Inferred) -> None:
        current = inferred.get(skill_id)
        if skill_id not in known and (current is None or candidate.level.rank > current.level.rank):
            inferred[skill_id] = candidate

    for skill in profile:
        if skill.skill_id is None:
            continue
        # You can't work with Node.js at a level without knowing JavaScript that well.
        for parent in graph.ancestors(skill.skill_id):
            if graph.is_area(parent.id):
                continue
            reason = (
                f"You know {skill.name} at {skill.level}, which is built on {parent.name}, "
                f"so you likely know {parent.name} at least as well."
            )
            offer(parent.id, Inferred(skill.level, reason))

    for rule in rules:
        source = next(
            (
                p
                for p in profile
                if p.skill_id in rule.when_any
                and p.level.rank >= rule.min_level.rank
                and p.years >= rule.min_years
            ),
            None,
        )
        if source is None:
            continue
        reason = f"Usually part of {source.years:g} years of {rule.label} with {source.name}."
        for implied in rule.implies:
            offer(implied.skill_id, Inferred(implied.level, reason))

    return inferred
