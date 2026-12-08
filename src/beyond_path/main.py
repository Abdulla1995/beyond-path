import os
from pathlib import Path
from typing import Annotated

from fastapi import FastAPI, HTTPException, Query, Request, status
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import Field
from starlette.datastructures import State

from beyond_path.advisor import DEFAULT_MODEL, ClaudeAdvisor, SkillAdvisor
from beyond_path.advisor_cache import CachedAdvisor
from beyond_path.gap import analyze
from beyond_path.goals import GoalCatalog
from beyond_path.inference import load_rules
from beyond_path.models import (
    Background,
    GapReport,
    Level,
    Profile,
    ProfileIn,
    SkillSearchResult,
)
from beyond_path.skill_graph import SkillGraph
from beyond_path.skill_search import search
from beyond_path.store import ProfileStore

ROOT = Path(__file__).resolve().parents[2]
SKILLS_FILE = ROOT / "skills.json"
GOALS_FILE = ROOT / "goals.json"
RULES_FILE = ROOT / "transfer_rules.json"
DB_FILE = Path(os.environ.get("BEYOND_PATH_DB", ROOT / "beyond_path.db"))
PACKAGE_DIR = Path(__file__).resolve().parent
templates = Jinja2Templates(directory=PACKAGE_DIR / "templates")


class GapRequest(ProfileIn):
    goal: str = Field(min_length=1, max_length=200)
    refresh_ai: bool = Field(False, description="Ask the LLM again instead of reusing its answer")


def run_analysis(state: State, data: ProfileIn, *, refresh_ai: bool = False) -> GapReport:
    """Validate skill ids and run gap analysis for a profile (saved or not)."""
    if not data.goal.strip():
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail="Enter a goal first.")
    ids = {*data.added, *data.removed, *(s.skill_id for s in data.skills if s.skill_id)}
    if unknown := sorted(ids - state.graph.skills.keys()):
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, detail=f"Unknown skill ids: {unknown}"
        )
    background = Background(total_years=data.total_years, experience=data.experience)
    if refresh_ai:
        state.advisor.forget(data.goal, data.skills, background)
    return analyze(
        data.goal,
        data.skills,
        graph=state.graph,
        catalog=state.catalog,
        advisor=state.advisor,
        rules=state.rules,
        background=background,
        added=data.added,
        removed=data.removed,
    )


def create_app(
    skills_file: Path = SKILLS_FILE,
    goals_file: Path = GOALS_FILE,
    advisor: SkillAdvisor | None = None,
    db_file: Path | None = None,
) -> FastAPI:
    app = FastAPI(title="BeyondPath")
    app.mount("/static", StaticFiles(directory=PACKAGE_DIR / "static"), name="static")
    graph = SkillGraph.from_file(skills_file)
    app.state.graph = graph
    app.state.catalog = GoalCatalog.from_file(goals_file)
    app.state.rules = load_rules(RULES_FILE)
    app.state.store = ProfileStore(db_file or DB_FILE)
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
        """Stateless analysis: nothing is saved."""
        return run_analysis(request.app.state, body, refresh_ai=body.refresh_ai)

    @app.post("/api/profiles", status_code=status.HTTP_201_CREATED)
    def create_profile(body: ProfileIn, request: Request) -> Profile:
        return request.app.state.store.create(body)

    @app.get("/api/profiles/{profile_id}")
    def get_profile(profile_id: str, request: Request) -> Profile:
        return _found(request.app.state.store.get(profile_id))

    @app.put("/api/profiles/{profile_id}")
    def update_profile(profile_id: str, body: ProfileIn, request: Request) -> Profile:
        return _found(request.app.state.store.update(profile_id, body))

    @app.post("/api/profiles/{profile_id}/analysis")
    def analyze_profile(profile_id: str, request: Request, refresh_ai: bool = False) -> GapReport:
        """Analyse a saved profile and store the report with it (D6)."""
        state = request.app.state
        profile = _found(state.store.get(profile_id))
        report = run_analysis(state, profile, refresh_ai=refresh_ai)
        state.store.save_report(profile_id, report)
        return report

    return app


def _found(profile: Profile | None) -> Profile:
    if profile is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Profile not found.")
    return profile


app = create_app()
