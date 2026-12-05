"""Load and query the skill taxonomy from skills.json.

The taxonomy is a forest of parent links only. Parents may appear after
their children in the file, so we index everything before resolving links.
"""

import json
from dataclasses import dataclass, field
from pathlib import Path


@dataclass(frozen=True, slots=True)
class Skill:
    id: int
    name: str
    parent_id: int | None


@dataclass(slots=True)
class SkillGraph:
    skills: dict[int, Skill]
    _children: dict[int, list[int]] = field(default_factory=dict, repr=False)

    def __post_init__(self) -> None:
        for skill in self.skills.values():
            if skill.parent_id is not None:
                self._children.setdefault(skill.parent_id, []).append(skill.id)

    @classmethod
    def from_file(cls, path: Path) -> "SkillGraph":
        raw = json.loads(path.read_text(encoding="utf-8"))
        skills = {item["id"]: Skill(item["id"], item["name"], item["parent_id"]) for item in raw}
        return cls(skills)

    def get(self, skill_id: int) -> Skill:
        return self.skills[skill_id]

    def find_by_name(self, name: str) -> Skill | None:
        wanted = name.casefold()
        return next((s for s in self.skills.values() if s.name.casefold() == wanted), None)

    def ancestors(self, skill_id: int) -> list[Skill]:
        """Parents from nearest to root, skipping links to unknown ids."""
        chain: list[Skill] = []
        seen: set[int] = {skill_id}
        parent_id = self.skills[skill_id].parent_id
        while parent_id is not None and parent_id in self.skills and parent_id not in seen:
            seen.add(parent_id)
            parent = self.skills[parent_id]
            chain.append(parent)
            parent_id = parent.parent_id
        return chain

    def children(self, skill_id: int) -> list[Skill]:
        return [self.skills[c] for c in self._children.get(skill_id, [])]

    def roots(self) -> list[Skill]:
        return [
            s for s in self.skills.values() if s.parent_id is None or s.parent_id not in self.skills
        ]
