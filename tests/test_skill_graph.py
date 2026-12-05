from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from beyond_path.main import SKILLS_FILE, create_app
from beyond_path.skill_graph import SkillGraph


@pytest.fixture(scope="module")
def graph() -> SkillGraph:
    return SkillGraph.from_file(SKILLS_FILE)


def test_ancestors_walk_to_root(graph: SkillGraph) -> None:
    angular = graph.find_by_name("angular")
    assert angular is not None
    assert [s.name for s in graph.ancestors(angular.id)] == ["TypeScript", "JavaScript"]


def test_parent_defined_after_child_is_resolved(graph: SkillGraph) -> None:
    # Microsoft Power Platform (749) points at MS 365 (743), listed later in the file.
    assert [s.name for s in graph.ancestors(749)] == ["MS 365"]


def test_children(graph: SkillGraph) -> None:
    names = {s.name for s in graph.children(92)}
    assert {"PostgreSQL", "MySQL", "SQLite"} <= names


def test_unknown_parent_is_treated_as_root(tmp_path: Path) -> None:
    data = tmp_path / "skills.json"
    data.write_text('[{"id": 1, "name": "Orphan", "parent_id": 999}]')
    graph = SkillGraph.from_file(data)
    assert graph.ancestors(1) == []
    assert [s.name for s in graph.roots()] == ["Orphan"]


def test_health() -> None:
    client = TestClient(create_app())
    body = client.get("/health").json()
    assert body["status"] == "ok"
    assert body["skills"] > 0
