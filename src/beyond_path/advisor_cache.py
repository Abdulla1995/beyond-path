"""Stable AI answers: same goal and profile → same suggestion for a minute (see D5)."""

import threading
import time
from collections import OrderedDict
from collections.abc import Callable, Hashable

from beyond_path.advisor import GoalSuggestion, SkillAdvisor, SkillMatch
from beyond_path.models import Background, GoalTemplate, ProfileSkill

type ProfileKey = tuple[tuple[int | None, str, str, float], ...]


def profile_key(profile: list[ProfileSkill]) -> ProfileKey:
    # repr() as sort key: skill_id may be None for custom skills, which can't compare to int.
    rows = ((p.skill_id, p.name.casefold(), p.level.value, p.years) for p in profile)
    return tuple(sorted(rows, key=repr))


def goal_key(
    goal: str, profile: list[ProfileSkill], background: Background | None = None
) -> tuple[str, ProfileKey, str]:
    extra = background.model_dump_json() if background else ""
    return " ".join(goal.casefold().split()), profile_key(profile), extra


class CachedAdvisor:
    """Wraps an advisor with a small LRU cache whose entries expire after `ttl` seconds.

    Failures are never cached.
    """

    def __init__(
        self,
        inner: SkillAdvisor,
        max_entries: int = 256,
        ttl: float = 60.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._inner = inner
        self._max = max_entries
        self._ttl = ttl
        self._clock = clock
        self._cache: OrderedDict[Hashable, tuple[float, GoalSuggestion | SkillMatch]] = (
            OrderedDict()
        )
        self._lock = threading.Lock()

    def suggest(
        self,
        goal: str,
        template: GoalTemplate | None,
        profile: list[ProfileSkill],
        background: Background | None = None,
    ) -> GoalSuggestion:
        key = ("suggest", *goal_key(goal, profile, background))
        if (hit := self._get(key)) is not None:
            return hit
        return self._put(key, self._inner.suggest(goal, template, profile, background))

    def match_skill(self, text: str) -> SkillMatch:
        key = ("match", " ".join(text.casefold().split()))
        if (hit := self._get(key)) is not None:
            return hit
        return self._put(key, self._inner.match_skill(text))

    def forget(
        self, goal: str, profile: list[ProfileSkill], background: Background | None = None
    ) -> None:
        """Drop the cached suggestion so the next analysis asks the LLM again."""
        with self._lock:
            self._cache.pop(("suggest", *goal_key(goal, profile, background)), None)

    def _get[T](self, key: Hashable) -> T | None:
        with self._lock:
            entry = self._cache.get(key)
            if entry is None:
                return None
            expires_at, value = entry
            if self._clock() >= expires_at:
                del self._cache[key]
                return None
            self._cache.move_to_end(key)
            return value

    def _put[T](self, key: Hashable, value: T) -> T:
        with self._lock:
            self._cache[key] = (self._clock() + self._ttl, value)
            self._cache.move_to_end(key)
            while len(self._cache) > self._max:
                self._cache.popitem(last=False)
        return value
