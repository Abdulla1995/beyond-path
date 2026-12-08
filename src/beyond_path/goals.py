"""Goal templates: hand-written goal → required skills (see D2)."""

import difflib
import re
from dataclasses import dataclass
from pathlib import Path

from pydantic import TypeAdapter

from beyond_path.models import GoalTemplate, Level, RequiredSkill
from beyond_path.skill_graph import SkillGraph

_templates = TypeAdapter(list[GoalTemplate])

# Seniority words shift every needed level: "Senior Go developer" needs Go at advanced.
SENIORITY_SHIFT = {
    "intern": -1,
    "trainee": -1,
    "junior": -1,
    "mid": 0,
    "middle": 0,
    "senior": 1,
    "lead": 1,
    "staff": 1,
    "principal": 1,
}
_SENIORITY_RE = re.compile(r"\b(" + "|".join(SENIORITY_SHIFT) + r")\b(-level)?", re.IGNORECASE)


@dataclass(frozen=True, slots=True)
class Seniority:
    label: str | None
    shift: int
    core: str  # the goal text without the seniority word


_ROLE_WORDS = {"developer", "engineer", "dev", "programmer"}


def _without_role_words(text: str) -> str:
    return " ".join(w for w in text.split() if w not in _ROLE_WORDS)


def read_seniority(goal: str) -> Seniority:
    match = _SENIORITY_RE.search(goal)
    if match is None:
        return Seniority(None, 0, goal)
    label = match.group(1).lower()
    core = " ".join(_SENIORITY_RE.sub(" ", goal).split())
    return Seniority(label, SENIORITY_SHIFT[label], core)


def shift_levels(template: GoalTemplate, shift: int) -> GoalTemplate:
    """Senior raises levels but never past advanced: expert is mastery, not a role need."""
    if shift == 0:
        return template

    def shifted(level: Level) -> Level:
        rank = level.rank + shift
        if shift > 0:
            rank = min(rank, max(level.rank, Level.ADVANCED.rank))
        return Level.from_rank(rank)

    skills = [r.model_copy(update={"min_level": shifted(r.min_level)}) for r in template.skills]
    return template.model_copy(update={"skills": skills})


def stack_goal(goal: str, graph: SkillGraph) -> GoalTemplate | None:
    """Build a template for a "new stack" goal: the named skill plus its parents.

    Umbrella areas are never steps (D4): "learn k8s" needs Kubernetes, not "DevOps",
    and an area goal such as "learn mobile" becomes the skills inside that area.
    """
    skill = graph.find_in_text(goal)
    if skill is None:
        return None
    if graph.is_area(skill.id):
        chain = [c for c in graph.children(skill.id) if not graph.is_area(c.id)]
    else:
        chain = [
            s for s in [*reversed(graph.ancestors(skill.id)), skill] if not graph.is_area(s.id)
        ]
    if not chain:
        return None
    area = graph.area_of(skill.id)
    return GoalTemplate(
        id=f"stack-{skill.id}",
        title=f"Learn {skill.name}",
        area=area.name if area else None,
        skills=[
            RequiredSkill(
                skill_id=s.id,
                min_level=Level.INTERMEDIATE,
                why=(
                    f"Your goal names {s.name}."
                    if s.id == skill.id
                    else f"{skill.name} builds on {s.name}."
                ),
            )
            for s in chain
        ],
    )


class GoalCatalog:
    def __init__(self, templates: list[GoalTemplate]) -> None:
        self.templates = templates
        self._by_key = {key.casefold(): t for t in templates for key in (t.title, *t.aliases)}

    @classmethod
    def from_file(cls, path: Path) -> "GoalCatalog":
        return cls(_templates.validate_json(path.read_bytes()))

    def get(self, template_id: str) -> GoalTemplate | None:
        return next((t for t in self.templates if t.id == template_id), None)

    def match(self, goal: str) -> GoalTemplate | None:
        """Exact title/alias match, then one contained in a longer sentence
        ("To be a backend python developer"), then a close fuzzy match for typos."""
        key = " ".join(goal.casefold().split())
        if template := self._by_key.get(key):
            return template
        for alias in sorted(self._by_key, key=len, reverse=True):
            if re.search(rf"\b{re.escape(alias)}\b", key):
                return self._by_key[alias]
        # Fuzzy-match only the distinctive words: "golang developer" must not match
        # "django developer" just because both end in "developer".
        distinctive = {_without_role_words(k): k for k in self._by_key}
        close = difflib.get_close_matches(_without_role_words(key), distinctive, n=1, cutoff=0.8)
        return self._by_key[distinctive[close[0]]] if close else None
