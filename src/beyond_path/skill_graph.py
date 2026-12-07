"""Load and query the skill taxonomy from skills.json.

The taxonomy is a forest of parent links only. Parents may appear after
their children in the file, so we index everything before resolving links.
"""

import difflib
import json
import re
from dataclasses import dataclass, field
from pathlib import Path

# Common short names people type for skills, keyed by casefolded alias.
ALIASES: dict[str, str] = {
    "go": "Golang",
    "go lang": "Golang",
    "js": "JavaScript",
    "ts": "TypeScript",
    "node": "Node.js",
    "nodejs": "Node.js",
    "react": "React.js",
    "vue": "Vue.js",
    "nest": "Nest.js",
    "next": "Next.js",
    "express": "Express.js",
    "postgres": "PostgreSQL",
    "k8s": "Kubernetes",
    "gcp": "Google Cloud",
    "dotnet": ".NET",
    "csharp": "C#",
    "cpp": "C++",
    "spring": "Spring Boot",
}

# Umbrella categories in skills.json (Mobile, DevOps, QA, ...): context, never a learning step (D4).
AREA_IDS: frozenset[int] = frozenset({60, 78, 177, 386, 388, 505, 743, 1336})

# Skill names contain ".", "#" and "+", so \b alone is not a safe word boundary.
_BEFORE = r"(?<![\w.#+])"
_AFTER = r"(?![\w#+])"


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

    def is_area(self, skill_id: int) -> bool:
        return skill_id in AREA_IDS

    def area_of(self, skill_id: int) -> Skill | None:
        """The umbrella area a skill belongs to, if any (the skill itself counts)."""
        chain = [self.skills[skill_id], *self.ancestors(skill_id)]
        return next((s for s in chain if self.is_area(s.id)), None)

    def find_by_name(self, name: str) -> Skill | None:
        wanted = name.casefold()
        return next((s for s in self.skills.values() if s.name.casefold() == wanted), None)

    def find_in_text(self, text: str) -> Skill | None:
        """Find the skill a free-text goal is about ("Lern Go lang" → Golang).

        Exact names and aliases win, longest first; otherwise a close fuzzy
        match on words of four letters or more catches typos ("kotln").
        """
        lowered = text.casefold()
        by_key = {s.name.casefold(): s for s in self.skills.values()}
        by_key |= {
            alias: skill for alias, name in ALIASES.items() if (skill := self.find_by_name(name))
        }
        for key in sorted(by_key, key=len, reverse=True):
            if re.search(_BEFORE + re.escape(key) + _AFTER, lowered):
                return by_key[key]

        for word in re.findall(r"[\w.#+]{4,}", lowered):
            close = difflib.get_close_matches(word, by_key, n=1, cutoff=0.85)
            if close:
                return by_key[close[0]]
        return None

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
