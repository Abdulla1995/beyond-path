from fastapi.testclient import TestClient

from beyond_path.advisor import AdvisorError, GoalSuggestion
from beyond_path.main import create_app
from beyond_path.models import Background, GoalTemplate, Level, ProfileIn, ProfileSkill
from beyond_path.store import ProfileStore


class RecordingAdvisor:
    def __init__(self) -> None:
        self.background: Background | None = None

    def suggest(
        self,
        goal: str,
        template: GoalTemplate | None,
        profile: list[ProfileSkill],
        background: Background | None = None,
    ) -> GoalSuggestion:
        self.background = background
        raise AdvisorError("LLM down")


AYSEL = {
    "name": "Aysel",
    "total_years": 6,
    "experience": "Backend developer at a fintech, built REST APIs in Laravel.",
    "goal": "Backend Python developer",
    "skills": [
        {"skill_id": 1, "name": "PHP", "level": "expert", "years": 5},
        {"skill_id": None, "name": "Rust", "level": "beginner", "years": 0.5},
    ],
    "removed": [19],
}


def test_store_round_trip_keeps_skill_order_and_custom_skills(tmp_path) -> None:
    store = ProfileStore(tmp_path / "p.db")
    created = store.create(ProfileIn(**AYSEL))
    loaded = store.get(created.id)
    assert loaded.name == "Aysel"
    assert loaded.total_years == 6
    assert [s.name for s in loaded.skills] == ["PHP", "Rust"]
    assert loaded.skills[1].skill_id is None
    assert loaded.skills[0].level is Level.EXPERT
    assert loaded.removed == [19]


def test_update_replaces_skills(tmp_path) -> None:
    store = ProfileStore(tmp_path / "p.db")
    created = store.create(ProfileIn(**AYSEL))
    changed = ProfileIn(**{**AYSEL, "skills": AYSEL["skills"][:1], "goal": "Data engineer"})
    updated = store.update(created.id, changed)
    assert updated.goal == "Data engineer"
    assert [s.name for s in updated.skills] == ["PHP"]
    assert store.update("missing", changed) is None


def test_profile_api_create_get_update() -> None:
    client = TestClient(create_app(advisor=RecordingAdvisor()))
    created = client.post("/api/profiles", json=AYSEL)
    assert created.status_code == 201
    profile_id = created.json()["id"]
    assert client.get(f"/api/profiles/{profile_id}").json()["experience"].startswith("Backend")
    updated = client.put(f"/api/profiles/{profile_id}", json={**AYSEL, "total_years": 7})
    assert updated.json()["total_years"] == 7
    assert client.get("/api/profiles/nope").status_code == 404


def test_saved_analysis_is_stored_and_uses_background() -> None:
    advisor = RecordingAdvisor()
    client = TestClient(create_app(advisor=advisor))
    profile_id = client.post("/api/profiles", json=AYSEL).json()["id"]

    report = client.post(f"/api/profiles/{profile_id}/analysis").json()
    assert report["matched_template"] == "Backend Python developer"
    assert [s["name"] for s in report["skipped"]] == ["Redis"]
    assert advisor.background.total_years == 6
    assert "Laravel" in advisor.background.experience

    stored = client.get(f"/api/profiles/{profile_id}").json()
    assert stored["last_report"] == report


def test_analysis_without_goal_is_rejected() -> None:
    client = TestClient(create_app(advisor=RecordingAdvisor()))
    profile_id = client.post("/api/profiles", json={**AYSEL, "goal": ""}).json()["id"]
    response = client.post(f"/api/profiles/{profile_id}/analysis")
    assert response.status_code == 422
    assert response.json()["detail"] == "Enter a goal first."


def test_experience_summary_is_limited() -> None:
    client = TestClient(create_app(advisor=RecordingAdvisor()))
    response = client.post("/api/profiles", json={**AYSEL, "experience": "x" * 501})
    assert response.status_code == 422
