import os
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from pydantic import BaseModel, Field

from beyond_path.advisor import DEFAULT_MODEL, ClaudeAdvisor, SkillAdvisor
from beyond_path.gap import analyze
from beyond_path.goals import GoalCatalog
from beyond_path.models import GapReport, ProfileSkill
from beyond_path.skill_graph import SkillGraph

ROOT = Path(__file__).resolve().parents[2]
SKILLS_FILE = ROOT / "skills.json"
GOALS_FILE = ROOT / "goals.json"


class GapRequest(BaseModel):
    goal: str = Field(min_length=1, max_length=200)
    skills: list[ProfileSkill] = Field(default_factory=list, max_length=100)
    added: list[int] = Field(default_factory=list, description="Skill ids the user adds")
    removed: list[int] = Field(default_factory=list, description="Skill ids the user removes")


def create_app(
    skills_file: Path = SKILLS_FILE,
    goals_file: Path = GOALS_FILE,
    advisor: SkillAdvisor | None = None,
) -> FastAPI:
    app = FastAPI(title="BeyondPath")
    graph = SkillGraph.from_file(skills_file)
    app.state.graph = graph
    app.state.catalog = GoalCatalog.from_file(goals_file)
    app.state.advisor = advisor or ClaudeAdvisor(
        graph, model=os.environ.get("BEYOND_PATH_MODEL", DEFAULT_MODEL)
    )

    @app.get("/health")
    def health() -> dict[str, str | int]:
        return {"status": "ok", "skills": len(app.state.graph.skills)}

    @app.post("/api/gap-analysis")
    def gap_analysis(body: GapRequest, request: Request) -> GapReport:
        state = request.app.state
        ids = {*body.added, *body.removed, *(s.skill_id for s in body.skills if s.skill_id)}
        if unknown := sorted(ids - state.graph.skills.keys()):
            raise HTTPException(422, detail=f"Unknown skill ids: {unknown}")
        return analyze(
            body.goal,
            body.skills,
            graph=state.graph,
            catalog=state.catalog,
            advisor=state.advisor,
            added=body.added,
            removed=body.removed,
        )

    return app


app = create_app()
