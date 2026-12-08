"""Stable AI answers (see D5).

- CachedAdvisor: same goal and profile → same suggestion for a minute, for any caller.
- PinnedAdvisor: a saved profile keeps its AI suggestion until its goal, skills or
  experience change, so skipping or adding goal skills never calls the LLM again.
"""

import json
import threading
import time
from collections import OrderedDict
from collections.abc import Callable, Hashable

from beyond_path.advisor import (
    GoalSuggestion,
    OrderArgument,
    PathTips,
    SkillAdvisor,
    SkillMatch,
    StepDraft,
)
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
        self._cache: OrderedDict[
            Hashable, tuple[float, GoalSuggestion | SkillMatch | PathTips | OrderArgument]
        ] = OrderedDict()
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

    def plan_tips(
        self,
        goal: str,
        steps: list[StepDraft],
        profile: list[ProfileSkill],
        background: Background | None = None,
    ) -> PathTips:
        steps_key = tuple(s.model_dump_json() for s in steps)
        key = ("plan", *goal_key(goal, profile, background), steps_key)
        if (hit := self._get(key)) is not None:
            return hit
        return self._put(key, self._inner.plan_tips(goal, steps, profile, background))

    def argue_order(
        self,
        goal: str,
        step: str,
        topic: str,
        prerequisites: list[str],
        profile: list[ProfileSkill],
        background: Background | None = None,
    ) -> OrderArgument:
        key = ("order", *goal_key(goal, profile, background), step, topic, tuple(prerequisites))
        if (hit := self._get(key)) is not None:
            return hit
        answer = self._inner.argue_order(goal, step, topic, prerequisites, profile, background)
        return self._put(key, answer)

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


def suggestion_key(
    goal: str, profile: list[ProfileSkill], background: Background | None = None
) -> str:
    """Stable text key for what the AI suggestion depends on."""
    return json.dumps(goal_key(goal, profile, background))


class PinnedAdvisor:
    """Reuses a saved suggestion while its key matches; records new ones for saving."""

    def __init__(
        self, inner: SkillAdvisor, saved: GoalSuggestion | None, saved_key: str | None
    ) -> None:
        self._inner = inner
        self.suggestion = saved
        self.key = saved_key
        self.reused = False

    def suggest(
        self,
        goal: str,
        template: GoalTemplate | None,
        profile: list[ProfileSkill],
        background: Background | None = None,
    ) -> GoalSuggestion:
        key = suggestion_key(goal, profile, background)
        if self.suggestion is not None and key == self.key:
            self.reused = True
            return self.suggestion
        self.suggestion = self._inner.suggest(goal, template, profile, background)
        self.key = key
        return self.suggestion

    def match_skill(self, text: str) -> SkillMatch:
        return self._inner.match_skill(text)

    def plan_tips(
        self,
        goal: str,
        steps: list[StepDraft],
        profile: list[ProfileSkill],
        background: Background | None = None,
    ) -> PathTips:
        return self._inner.plan_tips(goal, steps, profile, background)

    def argue_order(
        self,
        goal: str,
        step: str,
        topic: str,
        prerequisites: list[str],
        profile: list[ProfileSkill],
        background: Background | None = None,
    ) -> OrderArgument:
        return self._inner.argue_order(goal, step, topic, prerequisites, profile, background)
