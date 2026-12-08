"""Gap analysis: profile + goal → skills that are missing or below level (see D2, D4)."""

from collections.abc import Sequence

from beyond_path.advisor import AdvisorError, SkillAdvisor
from beyond_path.goals import GoalCatalog, read_seniority, shift_levels, stack_goal
from beyond_path.inference import Inferred, TransferRule, infer_known
from beyond_path.models import (
    AdvisorStatus,
    Background,
    GapItem,
    GapReport,
    GapStatus,
    Level,
    ProfileSkill,
    RequiredSkill,
    SkippedSkill,
    Source,
)
from beyond_path.skill_graph import SkillGraph

OUT_OF_SCOPE = "We couldn't match “{goal}” to our skill graph."


def analyze(
    goal: str,
    profile: list[ProfileSkill],
    *,
    graph: SkillGraph,
    catalog: GoalCatalog,
    advisor: SkillAdvisor,
    rules: Sequence[TransferRule] = (),
    background: Background | None = None,
    added: Sequence[int] = (),
    removed: Sequence[int] = (),
) -> GapReport:
    # Role templates first, then a "new stack" goal named in the text (see D2).
    # Seniority ("Senior", "Junior") is read first and shifts every needed level.
    seniority = read_seniority(goal)
    template = catalog.match(seniority.core) or stack_goal(seniority.core, graph)
    if template:
        template = shift_levels(template, seniority.shift)

    inferred = infer_known(profile, graph, list(rules))
    in_profile = {p.skill_id for p in profile}

    ai_reasons: dict[int, str] = {}
    advisor_status = AdvisorStatus.USED
    reason = "Pick a goal from the list or add skills manually."
    template_by_ai = False
    suggestion = None
    try:
        suggestion = advisor.suggest(goal, template, profile, background)
    except AdvisorError:
        advisor_status = AdvisorStatus.UNAVAILABLE
    else:
        # A goal the rules missed (e.g. in another language) may map to a template, but
        # only to one that exists: an invented id is ignored.
        picked = catalog.get(suggestion.template_id) if suggestion.template_id else None
        if template is None and picked:
            template, template_by_ai = shift_levels(picked, seniority.shift), True

    required: dict[int, tuple[RequiredSkill, Source]] = {}
    if template:
        required |= {r.skill_id: (r, Source.TEMPLATE) for r in template.skills}
    if suggestion is not None:
        if template or suggestion.in_scope:
            # The LLM may only add skills that exist in the graph; anything else is dropped.
            for s in suggestion.skills:
                if _learnable(s.skill_id, graph) and s.skill_id not in required:
                    required[s.skill_id] = (RequiredSkill(**s.model_dump()), Source.AI)
                    ai_reasons[s.skill_id] = f"AI: {s.reason}"
        else:
            reason = suggestion.reason
        # LLM guesses only fill gaps the rules left; rules stay the predictable baseline.
        for k in suggestion.likely_known:
            if _learnable(k.skill_id, graph) and k.skill_id not in in_profile:
                inferred.setdefault(k.skill_id, Inferred(k.level, f"AI: {k.reason}"))

    # The goal counts as recognised only if a template or the LLM produced skills for it.
    in_scope = bool(required)
    # "added" means "put it in my path": an AI recommendation or a likely-known skill
    # the user wants to learn anyway, or a new skill picked by the user.
    chosen = {skill_id for skill_id in added if skill_id in required}
    for skill_id in added:
        if skill_id in graph.skills and skill_id not in required:
            required[skill_id] = (
                RequiredSkill(skill_id=skill_id, min_level=Level.INTERMEDIATE),
                Source.USER,
            )
    # Removed skills are kept as "skipped" so the user can see and restore them.
    skipped = [
        SkippedSkill(skill_id=skill_id, name=graph.get(skill_id).name, source=entry[1])
        for skill_id in removed
        if (entry := required.pop(skill_id, None))
    ]

    message = None
    if not in_scope:
        manual = "Showing only the skills you added." if required else reason
        message = f"{OUT_OF_SCOPE.format(goal=goal.strip())} {manual}"

    levels = {p.skill_id: p.level for p in profile if p.skill_id is not None}
    items = [
        _gap_item(
            req,
            source,
            levels.get(skill_id),
            inferred.get(skill_id),
            ai_reasons.get(skill_id),
            graph,
            chosen=skill_id in chosen,
        )
        for skill_id, (req, source) in required.items()
    ]
    return GapReport(
        goal=goal,
        matched_template=template.title if template else None,
        template_by_ai=template_by_ai,
        area=template.area if template else None,
        seniority=seniority.label,
        in_scope=in_scope,
        message=message,
        advisor=advisor_status,
        items=items,
        skipped=skipped,
    )


def _learnable(skill_id: int, graph: SkillGraph) -> bool:
    """A graph skill that can be a learning step: not unknown, not an umbrella area (D4)."""
    return skill_id in graph.skills and not graph.is_area(skill_id)


def _gap_item(
    req: RequiredSkill,
    source: Source,
    current: Level | None,
    guess: Inferred | None,
    ai_reason: str | None,
    graph: SkillGraph,
    *,
    chosen: bool = False,
) -> GapItem:
    note = ai_reason or req.why
    if current is None and guess is not None:
        # An inferred level is shown for the user to confirm, never counted as "has".
        current, note = guess.level, guess.reason
        enough = current.rank >= req.min_level.rank
        status = GapStatus.LIKELY_KNOWN if enough else GapStatus.BELOW_LEVEL
    elif current is None:
        status = GapStatus.MISSING
    elif current.rank < req.min_level.rank:
        status = GapStatus.BELOW_LEVEL
    else:
        status = GapStatus.HAS
    return GapItem(
        skill_id=req.skill_id,
        name=graph.get(req.skill_id).name,
        required_level=req.min_level,
        current_level=current,
        status=status,
        source=source,
        note=note,
        in_path=_in_path(status, source, chosen),
    )


def _in_path(status: GapStatus, source: Source, chosen: bool) -> bool:
    """Required gaps are in the path; AI extras and likely-known skills only if chosen."""
    if status is GapStatus.HAS:
        return False
    if status is GapStatus.LIKELY_KNOWN or source is Source.AI:
        return chosen
    return True
