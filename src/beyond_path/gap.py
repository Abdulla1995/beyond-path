"""Gap analysis: profile + goal → skills that are missing or below level (see D2)."""

from beyond_path.advisor import AdvisorError, SkillAdvisor
from beyond_path.goals import GoalCatalog, stack_goal
from beyond_path.models import (
    AdvisorStatus,
    GapItem,
    GapReport,
    GapStatus,
    Level,
    ProfileSkill,
    RequiredSkill,
    Source,
)
from beyond_path.skill_graph import SkillGraph

OUT_OF_SCOPE = "We couldn't match this goal to our skill graph."


def analyze(
    goal: str,
    profile: list[ProfileSkill],
    *,
    graph: SkillGraph,
    catalog: GoalCatalog,
    advisor: SkillAdvisor,
    added: list[int] = (),
    removed: list[int] = (),
) -> GapReport:
    # Role templates first, then a "new stack" goal named in the text (see D2).
    template = catalog.match(goal) or stack_goal(goal, graph)
    required: dict[int, tuple[RequiredSkill, Source]] = {}
    if template:
        required |= {r.skill_id: (r, Source.TEMPLATE) for r in template.skills}

    advisor_status = AdvisorStatus.USED
    reason = "Pick a goal from the list or add skills manually."
    try:
        suggestion = advisor.suggest(goal, template)
    except AdvisorError:
        advisor_status = AdvisorStatus.UNAVAILABLE
    else:
        if template or suggestion.in_scope:
            # The LLM may only add skills that exist in the graph; anything else is dropped.
            for s in suggestion.skills:
                if s.skill_id in graph.skills and s.skill_id not in required:
                    required[s.skill_id] = (RequiredSkill(**s.model_dump()), Source.AI)
        else:
            reason = suggestion.reason

    # The goal counts as recognised only if a template or the LLM produced skills for it.
    in_scope = bool(required)
    for skill_id in added:
        if skill_id in graph.skills and skill_id not in required:
            required[skill_id] = (
                RequiredSkill(skill_id=skill_id, min_level=Level.INTERMEDIATE),
                Source.USER,
            )
    for skill_id in removed:
        required.pop(skill_id, None)

    message = None
    if not in_scope:
        manual = "Showing only the skills you added." if required else reason
        message = f"{OUT_OF_SCOPE} {manual}"

    levels = {p.skill_id: p.level for p in profile if p.skill_id is not None}
    items = [
        _gap_item(req, source, levels.get(skill_id), graph)
        for skill_id, (req, source) in required.items()
    ]
    return GapReport(
        goal=goal,
        matched_template=template.title if template else None,
        in_scope=in_scope,
        message=message,
        advisor=advisor_status,
        items=items,
    )


def _gap_item(
    req: RequiredSkill, source: Source, current: Level | None, graph: SkillGraph
) -> GapItem:
    if current is None:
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
    )
