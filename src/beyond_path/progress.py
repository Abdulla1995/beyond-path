"""Progress check: what's done, what's next, and what a path change keeps (see D8).

Done topics are keyed by (skill id, topic title), not by step position, so they
survive re-analysis, skipped skills and rebuilt paths.
"""

import math
from datetime import date, datetime, timedelta

from beyond_path.advisor import AdvisorError, SkillAdvisor
from beyond_path.models import (
    AdvisorStatus,
    Background,
    CatchUp,
    LearningPath,
    Level,
    NextUp,
    OrderCheck,
    PathChanges,
    ProfileSkill,
    ProgressReport,
    RecentSession,
    StepProgress,
    TopicProgress,
)
from beyond_path.skill_graph import SkillGraph

type DoneTopics = dict[int, dict[str, datetime]]  # skill id → topic title → done at
type StudiedMinutes = dict[int, dict[str, tuple[int, datetime]]]  # → (minutes, last session)


def compute_progress(
    path: LearningPath,
    done: DoneTopics,
    *,
    today: date,
    studied: StudiedMinutes | None = None,
    recent: list[tuple[int, str, datetime]] | None = None,
    done_levels: dict[int, dict[str, Level]] | None = None,
) -> ProgressReport:
    """Ticked topics count fully; logged sessions count toward the topic they were for."""
    studied = studied or {}
    minutes = path.minutes_per_day
    steps: list[StepProgress] = []
    hours_done = hours_left = 0.0
    next_up: NextUp | None = None

    for step in path.steps:
        # A tick counts only if it was made at this step's level or higher: generic topics
        # share titles across levels, and beginner "Basics" don't cover intermediate ones.
        levels = (done_levels or {}).get(step.skill_id, {})
        ticked_any = done.get(step.skill_id, {})
        ticked = {
            title: at
            for title, at in ticked_any.items()
            if title not in levels or levels[title].rank >= step.to_level.rank
        }
        logged = studied.get(step.skill_id, {})
        step_left = 0.0
        done_titles: list[str] = []
        topics: list[TopicProgress] = []
        for topic in step.topics:
            total = _sessions(topic.hours, minutes)
            spent = logged.get(topic.title, (0, None))[0] / 60
            finished = topic.title in ticked or spent >= topic.hours
            ticked_at = ticked_any.get(topic.title)
            earlier = ticked_at is not None and ticked_at < path.created_at
            too_low = topic.title in ticked_any and topic.title not in ticked
            left = 0.0 if finished else topic.hours - spent
            sessions_done = total if finished else min(total, int(spent * 60 // minutes))
            topics.append(
                TopicProgress(
                    title=topic.title,
                    sessions_done=sessions_done,
                    sessions_total=total,
                    sessions_logged=int(spent * 60 // minutes),
                    done=finished,
                    earlier=earlier,
                    earlier_level=levels.get(topic.title) if too_low else None,
                )
            )
            hours_done += topic.hours - left
            step_left += left
            if finished:
                done_titles.append(topic.title)
            elif next_up is None:
                next_up = NextUp(
                    skill_id=step.skill_id,
                    step=step.name,
                    topic=topic.title,
                    hours=round(left, 1),
                    sessions=_sessions(left, minutes),
                    sessions_done=sessions_done,
                    sessions_total=total,
                )
        hours_left += step_left
        steps.append(
            StepProgress(
                skill_id=step.skill_id,
                name=step.name,
                done_topics=done_titles,
                total_topics=len(step.topics),
                hours_left=round(step_left, 1),
                done=len(done_titles) == len(step.topics),
                topics=topics,
            )
        )

    total_hours = hours_done + hours_left
    sessions_left = _sessions(hours_left, minutes)
    # Only this path's topics count: sessions from an earlier path stay stored but
    # must not make today look studied.
    in_path = {(step.skill_id, topic.title) for step in path.steps for topic in step.topics}
    step_names = {step.skill_id: step.name for step in path.steps}
    ticks = [
        at
        for sid, topics in done.items()
        for title, at in topics.items()
        if (sid, title) in in_path
    ]
    sessions = [
        at
        for sid, topics in studied.items()
        for title, (spent, at) in topics.items()
        if (sid, title) in in_path and spent > 0
    ]
    last = max(ticks + sessions, default=None)
    last_session = max(sessions, default=None)
    finish = today + timedelta(days=sessions_left)
    return ProgressReport(
        percent=round(100 * hours_done / total_hours) if total_hours else 100,
        hours_done=round(hours_done, 1),
        hours_left=round(hours_left, 1),
        sessions_left=sessions_left,
        finish_date=finish,
        steps=steps,
        next=next_up,
        last_activity=last,
        last_session_at=last_session,
        recent_sessions=[
            RecentSession(skill_id=sid, step=step_names[sid], topic=title, at=at)
            for sid, title, at in sorted(recent or [], key=lambda r: r[2])
            if (sid, title) in in_path
        ],
        message=_message(next_up, last, today, finish),
        catch_up=_catch_up(path, hours_left, finish, today) if next_up else None,
    )


def diff_paths(
    old: LearningPath | None,
    new: LearningPath,
    done: DoneTopics,
    done_levels: dict[int, dict[str, Level]] | None = None,
) -> PathChanges | None:
    """Compare a rebuilt path with the previous one; None for a first path."""
    if old is None:
        return None
    old_ids = {s.skill_id: s.name for s in old.steps}
    new_ids = {s.skill_id: s.name for s in new.steps}
    carried = sum(
        1
        for step in new.steps
        for topic in step.topics
        if topic.title in done.get(step.skill_id, {})
        and _level_ok(done_levels, step.skill_id, topic.title, step.to_level)
    )
    return PathChanges(
        kept=[name for sid, name in new_ids.items() if sid in old_ids],
        added=[name for sid, name in new_ids.items() if sid not in old_ids],
        removed=[name for sid, name in old_ids.items() if sid not in new_ids],
        carried_topics=carried,
    )


MAX_MINUTES_PER_DAY = 480


def _catch_up(path: LearningPath, hours_left: float, finish: date, today: date) -> CatchUp | None:
    """Missed days push the finish date past the plan: say how far, and what keeps the plan.

    Studying on each of the days left until the planned date fits the remaining hours if
    each session is hours left ÷ days left, rounded up to 5 minutes.
    """
    behind = (finish - path.finish_date).days
    if behind <= 0:
        return None
    days_left = (path.finish_date - today).days
    minutes = None
    if days_left > 0:
        needed = math.ceil(round(hours_left * 60, 6) / days_left / 5) * 5
        if needed <= MAX_MINUTES_PER_DAY:
            minutes = max(needed, path.minutes_per_day + 5)
    return CatchUp(planned_finish=path.finish_date, days_behind=behind, minutes_per_day=minutes)


def _sessions(hours: float, minutes_per_day: int) -> int:
    return math.ceil(round(hours * 60, 6) / minutes_per_day)


def _message(
    next_up: NextUp | None, last: datetime | None, today: date, finish: date
) -> str | None:
    if next_up is None:
        return "Path complete. Well done!" if last else None
    if last is None:
        return f"Start with “{next_up.topic}” in {next_up.step}."
    away = (today - last.date()).days
    if away >= 2:
        # A missed day never breaks anything: the plan just continues from today.
        return (
            f"Welcome back! Nothing is lost after {away} days away. Pick up with "
            f"“{next_up.topic}”; your finish date is now {finish:%d %b %Y}."
        )
    return None  # the "Next up" line already says it


def check_order(
    path: LearningPath,
    progress: ProgressReport,
    skill_id: int,
    topic: str,
    *,
    graph: SkillGraph,
    advisor: SkillAdvisor,
    profile: list[ProfileSkill],
    background: Background | None = None,
) -> OrderCheck:
    """Argue when a tick skips work it really builds on (D9); the user still decides.

    Between steps, only graph ancestors count (FastAPI builds on Python, Docker doesn't).
    Inside a step, the first topic (basics) and the last one (the project) anchor the
    order; the topics in between are free.
    """
    step = next(s for s in path.steps if s.skill_id == skill_id)
    status = {s.skill_id: s for s in progress.steps}
    ancestors = {a.id for a in graph.ancestors(skill_id)}
    blocking_steps = [
        status[s.skill_id].name
        for s in path.steps
        if s.skill_id in ancestors and not status[s.skill_id].done
    ]
    blocking = blocking_steps or _skipped_topics(status[skill_id], topic)
    if not blocking:
        return OrderCheck(ok=True)

    try:
        answer = advisor.argue_order(path.goal, step.name, topic, blocking, profile, background)
        return OrderCheck(
            ok=False, prerequisites=blocking, argument=answer.argument, advisor=AdvisorStatus.USED
        )
    except AdvisorError:
        return OrderCheck(
            ok=False,
            prerequisites=blocking,
            argument=_rule_argument(
                step.name, topic, blocking, status, from_steps=bool(blocking_steps)
            ),
            advisor=AdvisorStatus.UNAVAILABLE,
        )


def _skipped_topics(step: StepProgress, topic: str) -> list[str]:
    """Earlier topics in the same step that this tick would jump over."""
    titles = [t.title for t in step.topics]
    if topic not in titles:
        return []
    index = titles.index(topic)
    first = step.topics[0]
    skipped = []
    if index > 0 and not first.done and first.sessions_done == 0:
        skipped.append(first.title)  # basics not even started
    if index == len(titles) - 1 and index > 0:
        skipped += [t.title for t in step.topics[:index] if not t.done and t.title not in skipped]
    return skipped


def _rule_argument(
    step: str,
    topic: str,
    blocking: list[str],
    status: dict[int, StepProgress],
    *,
    from_steps: bool,
) -> str:
    if from_steps:
        first = next(s for s in status.values() if s.name == blocking[0])
        reason = (
            f"{step} builds on {first.name}, which isn't done yet "
            f"({len(first.done_topics)}/{first.total_topics} topics). Finishing {first.name} "
            f"first usually makes {step} faster to learn."
        )
    else:
        earlier = ", ".join(f"“{t}”" for t in blocking)
        reason = (
            f"“{topic}” builds on {earlier} in {step}, which you haven't finished yet. "
            "Doing them in order usually makes this one faster."
        )
    return f"{reason} If you already know “{topic}”, tick it anyway: it's your call."


def _level_ok(
    levels: dict[int, dict[str, Level]] | None, skill_id: int, title: str, needed: Level
) -> bool:
    level = (levels or {}).get(skill_id, {}).get(title)
    return level is None or level.rank >= needed.rank
