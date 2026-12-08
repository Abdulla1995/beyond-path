import math
import os
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Annotated

from fastapi import FastAPI, HTTPException, Query, Request, status
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import Field
from starlette.datastructures import State

from beyond_path.advisor import DEFAULT_MODEL, ClaudeAdvisor, OfflineAdvisor, SkillAdvisor
from beyond_path.advisor_cache import CachedAdvisor, PinnedAdvisor
from beyond_path.gap import analyze
from beyond_path.goals import GoalCatalog
from beyond_path.inference import load_rules
from beyond_path.models import (
    Background,
    GapReport,
    LearningPath,
    Level,
    OrderCheck,
    Profile,
    ProfileIn,
    ProgressReport,
    SessionDone,
    SkillSearchResult,
    TopicDone,
)
from beyond_path.planner import build_path, load_topics
from beyond_path.progress import check_order, compute_progress, diff_paths
from beyond_path.skill_graph import SkillGraph
from beyond_path.skill_search import search
from beyond_path.store import ProfileStore

ROOT = Path(__file__).resolve().parents[2]
SKILLS_FILE = ROOT / "skills.json"
GOALS_FILE = ROOT / "goals.json"
RULES_FILE = ROOT / "transfer_rules.json"
TOPICS_FILE = ROOT / "topics.json"
DB_FILE = Path(os.environ.get("BEYOND_PATH_DB", ROOT / "beyond_path.db"))
PACKAGE_DIR = Path(__file__).resolve().parent
# The page's AI switch (D2). Per request, so turning AI off affects only that browser.
AI_HEADER = "X-BeyondPath-AI"
OFFLINE = OfflineAdvisor()
templates = Jinja2Templates(directory=PACKAGE_DIR / "templates")


class GapRequest(ProfileIn):
    goal: str = Field(min_length=1, max_length=200)
    refresh_ai: bool = Field(False, description="Ask the LLM again instead of reusing its answer")


def run_analysis(
    state: State,
    data: ProfileIn,
    *,
    refresh_ai: bool = False,
    advisor: SkillAdvisor | None = None,
) -> GapReport:
    """Validate skill ids and run gap analysis for a profile (saved or not)."""
    if not data.goal.strip():
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail="Enter a goal first.")
    ids = {*data.added, *data.removed, *(s.skill_id for s in data.skills if s.skill_id)}
    if unknown := sorted(ids - state.graph.skills.keys()):
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, detail=f"Unknown skill ids: {unknown}"
        )
    background = Background.of(data.total_years, data.experience, data.skills)
    if refresh_ai:
        state.advisor.forget(data.goal, data.skills, background)
    return analyze(
        data.goal,
        data.skills,
        graph=state.graph,
        catalog=state.catalog,
        advisor=advisor or state.advisor,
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
    app.state.topics = load_topics(TOPICS_FILE)
    app.state.store = ProfileStore(db_file or DB_FILE)
    app.state.advisor = CachedAdvisor(
        advisor
        or ClaudeAdvisor(
            graph,
            model=os.environ.get("BEYOND_PATH_MODEL", DEFAULT_MODEL),
            goals=app.state.catalog.templates,
        )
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
        return search(q, graph=state.graph, advisor=_advisor(request), use_ai=ai)

    @app.get("/health")
    def health() -> dict[str, str | int]:
        return {"status": "ok", "skills": len(app.state.graph.skills)}

    @app.post("/api/gap-analysis")
    def gap_analysis(body: GapRequest, request: Request) -> GapReport:
        """Stateless analysis: nothing is saved."""
        return run_analysis(
            request.app.state, body, refresh_ai=body.refresh_ai, advisor=_advisor(request)
        )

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
        if not _ai_on(request):
            # AI off: no saved AI answer either, so the result is what rules alone give.
            report = run_analysis(state, profile, advisor=OFFLINE)
            state.store.save_report(profile_id, report)
            return report
        saved, key = (None, None) if refresh_ai else state.store.get_ai(profile_id)
        pinned = PinnedAdvisor(state.advisor, saved, key)
        report = run_analysis(state, profile, refresh_ai=refresh_ai, advisor=pinned)
        if pinned.suggestion is not None and not pinned.reused:
            state.store.save_ai(profile_id, pinned.suggestion, pinned.key)
        state.store.save_report(profile_id, report)
        return report

    @app.post("/api/profiles/{profile_id}/path")
    def build_profile_path(
        profile_id: str,
        request: Request,
        minutes_per_day: Annotated[int, Query(ge=20, le=480)] = 20,
    ) -> LearningPath:
        """Build the learning path from the profile's last gap analysis and store it (D7)."""
        state = request.app.state
        profile = _found(state.store.get(profile_id))
        if profile.last_report is None or not profile.last_report.items:
            raise HTTPException(
                status.HTTP_409_CONFLICT, detail="Run a gap analysis with a recognised goal first."
            )
        path = build_path(
            profile.last_report,
            profile.skills,
            graph=state.graph,
            topics=state.topics,
            advisor=_advisor(request),
            background=Background.of(profile.total_years, profile.experience, profile.skills),
            minutes_per_day=minutes_per_day,
            # AI off: don't reuse earlier AI tips and hours either.
            previous=profile.last_path if _ai_on(request) else None,
        )
        path.changes = diff_paths(
            profile.last_path,
            path,
            state.store.done_topics(profile_id),
            state.store.done_levels(profile_id),
        )
        # The plan is when the work still left ends: finished topics take no more days.
        path.finish_date = _progress(state, profile_id, path).finish_date
        state.store.save_path(profile_id, path)
        return path

    @app.get("/api/profiles/{profile_id}/progress")
    def get_progress(profile_id: str, request: Request) -> ProgressReport:
        """What's done, what's next and when you'll finish, counted from today (D8)."""
        state = request.app.state
        path = _path_of(_found(state.store.get(profile_id)))
        return _progress(state, profile_id, path)

    @app.put("/api/profiles/{profile_id}/progress")
    def mark_topic(profile_id: str, body: TopicDone, request: Request) -> ProgressReport:
        state = request.app.state
        path = _path_of(_found(state.store.get(profile_id)))
        step = next((s for s in path.steps if s.skill_id == body.skill_id), None)
        if step is None or body.topic not in {t.title for t in step.topics}:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_CONTENT, detail="That topic isn't in your path."
            )
        state.store.set_topic(profile_id, body.skill_id, body.topic, body.done, step.to_level)
        if not body.done:
            # A topic whose time is fully logged would stay done by time alone,
            # so unticking it goes back to its last session.
            topic = next(t for t in step.topics if t.title == body.topic)
            sessions = math.ceil(round(topic.hours * 60, 6) / path.minutes_per_day)
            last_session = (sessions - 1) * path.minutes_per_day
            state.store.cap_minutes(profile_id, body.skill_id, body.topic, last_session)
        return _progress(state, profile_id, path)

    @app.post("/api/profiles/{profile_id}/progress/complete")
    def complete_path(profile_id: str, request: Request) -> ProgressReport:
        """Tick every topic, e.g. for someone who already finished the path elsewhere."""
        state = request.app.state
        path = _path_of(_found(state.store.get(profile_id)))
        for step in path.steps:
            for topic in step.topics:
                state.store.set_topic(profile_id, step.skill_id, topic.title, True, step.to_level)
        return _progress(state, profile_id, path)

    @app.post("/api/profiles/{profile_id}/demo/skip-days")
    def skip_days(
        profile_id: str, request: Request, days: Annotated[int, Query(ge=1, le=30)] = 3
    ) -> ProgressReport:
        """Demo only: act as if the path was built and studied `days` earlier, so missed
        days and the catch-up advice can be shown without waiting."""
        state = request.app.state
        path = _path_of(_found(state.store.get(profile_id)))
        delta = timedelta(days=days)
        state.store.shift_history(profile_id, delta)
        path.created_at -= delta
        path.finish_date -= delta
        state.store.save_path(profile_id, path)
        return _progress(state, profile_id, path)

    @app.post("/api/profiles/{profile_id}/progress/check-order")
    def check_topic_order(profile_id: str, body: TopicDone, request: Request) -> OrderCheck:
        """Before ticking: does this skip an unfinished prerequisite? If so, argue (D9)."""
        state = request.app.state
        profile = _found(state.store.get(profile_id))
        path = _path_of(profile)
        if not any(s.skill_id == body.skill_id for s in path.steps):
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_CONTENT, detail="That topic isn't in your path."
            )
        return check_order(
            path,
            _progress(state, profile_id, path),
            body.skill_id,
            body.topic,
            graph=state.graph,
            advisor=_advisor(request),
            profile=profile.skills,
            background=Background.of(profile.total_years, profile.experience, profile.skills),
        )

    @app.post("/api/profiles/{profile_id}/progress/sessions")
    def log_session(profile_id: str, body: SessionDone, request: Request) -> ProgressReport:
        """Log one session of the user's daily minutes, by default on the next topic (D8)."""
        state = request.app.state
        path = _path_of(_found(state.store.get(profile_id)))
        skill_id, topic = body.skill_id, body.topic
        if topic is None:
            current = _progress(state, profile_id, path).next
            if current is None:
                raise HTTPException(status.HTTP_409_CONFLICT, detail="Your path is complete.")
            skill_id, topic = current.skill_id, current.topic
        step = next((s for s in path.steps if s.skill_id == skill_id), None)
        if step is None or topic not in {t.title for t in step.topics}:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_CONTENT, detail="That topic isn't in your path."
            )
        if body.undo:
            state.store.undo_session(profile_id, skill_id, topic)
        else:
            state.store.add_session(profile_id, skill_id, topic, path.minutes_per_day)
        return _progress(state, profile_id, path)

    return app


def _progress(state: State, profile_id: str, path: LearningPath) -> ProgressReport:
    return compute_progress(
        path,
        state.store.done_topics(profile_id),
        studied=state.store.studied_minutes(profile_id),
        done_levels=state.store.done_levels(profile_id),
        recent=state.store.sessions_since(profile_id, datetime.now(UTC) - timedelta(days=2)),
        today=_today(),
    )


def _ai_on(request: Request) -> bool:
    return request.headers.get(AI_HEADER, "on").lower() != "off"


def _advisor(request: Request) -> SkillAdvisor:
    return request.app.state.advisor if _ai_on(request) else OFFLINE


def _path_of(profile: Profile) -> LearningPath:
    if profile.last_path is None:
        raise HTTPException(status.HTTP_409_CONFLICT, detail="Build your learning path first.")
    return profile.last_path


def _today() -> date:
    return datetime.now(UTC).date()


def _found(profile: Profile | None) -> Profile:
    if profile is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Profile not found.")
    return profile


app = create_app()
