import os
from pathlib import Path
from typing import Annotated

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel, Field

from beyond_path.advisor import DEFAULT_MODEL, ClaudeAdvisor, SkillAdvisor
from beyond_path.advisor_cache import CachedAdvisor
from beyond_path.gap import analyze
from beyond_path.goals import GoalCatalog
from beyond_path.inference import load_rules
from beyond_path.models import GapReport, Level, ProfileSkill, SkillSearchResult
from beyond_path.skill_graph import SkillGraph
from beyond_path.skill_search import search

ROOT = Path(__file__).resolve().parents[2]
SKILLS_FILE = ROOT / "skills.json"
GOALS_FILE = ROOT / "goals.json"
RULES_FILE = ROOT / "transfer_rules.json"
PACKAGE_DIR = Path(__file__).resolve().parent
templates = Jinja2Templates(directory=PACKAGE_DIR / "templates")


class GapRequest(BaseModel):
    goal: str = Field(min_length=1, max_length=200)
    skills: list[ProfileSkill] = Field(default_factory=list, max_length=100)
    added: list[int] = Field(default_factory=list, description="Skill ids the user adds")
    removed: list[int] = Field(default_factory=list, description="Skill ids the user removes")
    refresh_ai: bool = Field(False, description="Ask the LLM again instead of reusing its answer")


def create_app(
    skills_file: Path = SKILLS_FILE,
    goals_file: Path = GOALS_FILE,
    advisor: SkillAdvisor | None = None,
) -> FastAPI:
    app = FastAPI(title="BeyondPath")
    app.mount("/static", StaticFiles(directory=PACKAGE_DIR / "static"), name="static")
    graph = SkillGraph.from_file(skills_file)
    app.state.graph = graph
    app.state.catalog = GoalCatalog.from_file(goals_file)
    app.state.rules = load_rules(RULES_FILE)
    app.state.advisor = CachedAdvisor(
        advisor or ClaudeAdvisor(graph, model=os.environ.get("BEYOND_PATH_MODEL", DEFAULT_MODEL))
    )

    @app.get("/", response_class=HTMLResponse, include_in_schema=False)
    def index(request: Request) -> HTMLResponse:
        return templates.TemplateResponse(
            request,
            "index.html",
            {"goals": request.app.state.catalog.templates, "levels": list(Level)},
        )

    @app.get("/api/skills/search")
    def search_skills(
        request: Request,
        q: Annotated[str, Query(min_length=1, max_length=60)],
        ai: bool = False,
    ) -> SkillSearchResult:
        state = request.app.state
        return search(q, graph=state.graph, advisor=state.advisor, use_ai=ai)

    @app.get("/health")
    def health() -> dict[str, str | int]:
        return {"status": "ok", "skills": len(app.state.graph.skills)}

    @app.post("/api/gap-analysis")
    def gap_analysis(body: GapRequest, request: Request) -> GapReport:
        state = request.app.state
        ids = {*body.added, *body.removed, *(s.skill_id for s in body.skills if s.skill_id)}
        if unknown := sorted(ids - state.graph.skills.keys()):
            raise HTTPException(422, detail=f"Unknown skill ids: {unknown}")
        if body.refresh_ai:
            state.advisor.forget(body.goal, body.skills)
        return analyze(
            body.goal,
            body.skills,
            graph=state.graph,
            catalog=state.catalog,
            advisor=state.advisor,
            rules=state.rules,
            added=body.added,
            removed=body.removed,
        )

    return app


app = create_app()
