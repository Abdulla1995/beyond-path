"""Goal templates: hand-written goal → required skills (see D2)."""

import difflib
from pathlib import Path

from pydantic import TypeAdapter

from beyond_path.models import GoalTemplate, Level, RequiredSkill
from beyond_path.skill_graph import SkillGraph

_templates = TypeAdapter(list[GoalTemplate])


def stack_goal(goal: str, graph: SkillGraph) -> GoalTemplate | None:
    """Build a template for a "new stack" goal: the named skill plus its parents."""
    skill = graph.find_in_text(goal)
    if skill is None:
        return None
    chain = [*reversed(graph.ancestors(skill.id)), skill]
    return GoalTemplate(
        id=f"stack-{skill.id}",
        title=f"Learn {skill.name}",
        skills=[RequiredSkill(skill_id=s.id, min_level=Level.INTERMEDIATE) for s in chain],
    )


class GoalCatalog:
    def __init__(self, templates: list[GoalTemplate]) -> None:
        self.templates = templates
        self._by_key = {key.casefold(): t for t in templates for key in (t.title, *t.aliases)}

    @classmethod
    def from_file(cls, path: Path) -> "GoalCatalog":
        return cls(_templates.validate_json(path.read_bytes()))

    def match(self, goal: str) -> GoalTemplate | None:
        """Exact title/alias match first, then a close fuzzy match for typos."""
        key = goal.strip().casefold()
        if template := self._by_key.get(key):
            return template
        close = difflib.get_close_matches(key, self._by_key, n=1, cutoff=0.8)
        return self._by_key[close[0]] if close else None
