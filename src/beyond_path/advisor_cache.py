"""Stable AI answers: same goal and profile → same suggestion until refreshed (see D5)."""

import threading
from collections import OrderedDict
from collections.abc import Hashable

from beyond_path.advisor import GoalSuggestion, SkillAdvisor, SkillMatch
from beyond_path.models import GoalTemplate, ProfileSkill

type ProfileKey = tuple[tuple[int | None, str, str, float], ...]


def profile_key(profile: list[ProfileSkill]) -> ProfileKey:
    # repr() as sort key: skill_id may be None for custom skills, which can't compare to int.
    rows = ((p.skill_id, p.name.casefold(), p.level.value, p.years) for p in profile)
    return tuple(sorted(rows, key=repr))


def goal_key(goal: str, profile: list[ProfileSkill]) -> tuple[str, ProfileKey]:
    return " ".join(goal.casefold().split()), profile_key(profile)


class CachedAdvisor:
    """Wraps an advisor with a small LRU cache. Failures are never cached."""

    def __init__(self, inner: SkillAdvisor, max_entries: int = 256) -> None:
        self._inner = inner
        self._max = max_entries
        self._cache: OrderedDict[Hashable, GoalSuggestion | SkillMatch] = OrderedDict()
        self._lock = threading.Lock()

    def suggest(
        self, goal: str, template: GoalTemplate | None, profile: list[ProfileSkill]
    ) -> GoalSuggestion:
        key = ("suggest", *goal_key(goal, profile))
        if (hit := self._get(key)) is not None:
            return hit
        return self._put(key, self._inner.suggest(goal, template, profile))

    def match_skill(self, text: str) -> SkillMatch:
        key = ("match", " ".join(text.casefold().split()))
        if (hit := self._get(key)) is not None:
            return hit
        return self._put(key, self._inner.match_skill(text))

    def forget(self, goal: str, profile: list[ProfileSkill]) -> None:
        """Drop the cached suggestion so the next analysis asks the LLM again."""
        with self._lock:
            self._cache.pop(("suggest", *goal_key(goal, profile)), None)

    def _get[T](self, key: Hashable) -> T | None:
        with self._lock:
            if key in self._cache:
                self._cache.move_to_end(key)
                return self._cache[key]
        return None

    def _put[T](self, key: Hashable, value: T) -> T:
        with self._lock:
            self._cache[key] = value
            self._cache.move_to_end(key)
            while len(self._cache) > self._max:
                self._cache.popitem(last=False)
        return value
