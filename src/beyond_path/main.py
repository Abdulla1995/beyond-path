from pathlib import Path

from fastapi import FastAPI

from beyond_path.skill_graph import SkillGraph

SKILLS_FILE = Path(__file__).resolve().parents[2] / "skills.json"


def create_app(skills_file: Path = SKILLS_FILE) -> FastAPI:
    app = FastAPI(title="BeyondPath")
    app.state.graph = SkillGraph.from_file(skills_file)

    @app.get("/health")
    def health() -> dict[str, str | int]:
        return {"status": "ok", "skills": len(app.state.graph.skills)}

    return app


app = create_app()
