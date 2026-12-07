"""Skill search for the profile form: rules first, LLM only on request (see D3)."""

import difflib

from beyond_path.advisor import AdvisorError, SkillAdvisor
from beyond_path.models import AdvisorStatus, SkillOption, SkillSearchResult
from beyond_path.skill_graph import ALIASES, Skill, SkillGraph


def rank(query: str, graph: SkillGraph, limit: int = 8) -> list[Skill]:
    """Rank graph skills for a typed query: exact, alias, prefix, substring, then fuzzy."""
    q = query.strip().casefold()
    if not q:
        return []
    names = {s.name.casefold(): s for s in graph.skills.values()}
    aliases = {a: s for a, n in ALIASES.items() if (s := graph.find_by_name(n))}
    keys = names | aliases

    ranked: dict[int, Skill] = {}
    candidates = [
        [keys[q]] if q in keys else [],
        [s for k, s in sorted(names.items()) if k.startswith(q)],
        [s for k, s in sorted(names.items()) if q in k],
        [keys[k] for k in difflib.get_close_matches(q, keys, n=limit, cutoff=0.6)],
    ]
    for group in candidates:
        for skill in group:
            ranked.setdefault(skill.id, skill)
    return list(ranked.values())[:limit]


def search(
    query: str, *, graph: SkillGraph, advisor: SkillAdvisor, use_ai: bool = False
) -> SkillSearchResult:
    matches = [_option(s, graph) for s in rank(query, graph)]
    if not use_ai:
        return SkillSearchResult(query=query, matches=matches, advisor=AdvisorStatus.SKIPPED)

    try:
        match = advisor.match_skill(query)
    except AdvisorError:
        return SkillSearchResult(
            query=query,
            matches=matches,
            advisor=AdvisorStatus.UNAVAILABLE,
            note="AI matching is unavailable right now; showing standard suggestions.",
        )
    # Only an id that exists in the graph is accepted; the LLM can't invent skills.
    if match.skill_id is None or match.skill_id not in graph.skills:
        return SkillSearchResult(
            query=query,
            matches=matches,
            advisor=AdvisorStatus.USED,
            note="AI found no matching skill. You can add it as a custom skill.",
        )
    best = _option(graph.get(match.skill_id), graph)
    rest = [m for m in matches if m.id != best.id]
    return SkillSearchResult(
        query=query, matches=[best, *rest], advisor=AdvisorStatus.USED, note=match.reason
    )


def _option(skill: Skill, graph: SkillGraph) -> SkillOption:
    parents = graph.ancestors(skill.id)
    return SkillOption(id=skill.id, name=skill.name, parent=parents[0].name if parents else None)
