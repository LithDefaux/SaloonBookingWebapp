"""Checks the folder rules from the README."""

import ast
from graphlib import TopologicalSorter
from pathlib import Path

import pytest

APP = Path(__file__).parent.parent / "app"
SERVICES = sorted(path.name for path in (APP / "services").iterdir() if (path / "__init__.py").exists())
MODULES = sorted((APP / "services").glob("*/*.py"))


def imports(path):
    """Imports as paths, like 'services/catalog/service'."""
    found = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.ImportFrom) and node.level:
            base = path.parents[node.level - 1].relative_to(APP)
            module = base.joinpath(*(node.module or "").split(".")) if node.module else base
            found.add(module.as_posix())
            found.update((module / alias.name).as_posix() for alias in node.names)
    return found


@pytest.mark.parametrize("path", MODULES, ids=lambda path: f"{path.parent.name}/{path.name}")
def test_only_repositories_touch_the_database(path):
    if path.name != "repository.py":
        calls = {node.func.attr for node in ast.walk(ast.parse(path.read_text(encoding="utf-8")))
                 if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)}
        assert not calls & {"execute", "executemany", "executescript"}


@pytest.mark.parametrize("path", MODULES, ids=lambda path: f"{path.parent.name}/{path.name}")
def test_layers_are_not_skipped(path):
    used = {name for name in imports(path) if name.endswith("/repository")}
    allowed = {f"services/{path.parent.name}/repository"} if path.name == "service.py" else set()
    assert used <= allowed  # only its own service.py
    if path.name in ("service.py", "repository.py"):
        assert not [name for name in imports(path) if name.endswith("routes")]


def test_services_do_not_depend_on_each_other_in_a_circle():
    graph = {
        name: {other for other in SERVICES if other != name and any(
            used.startswith(f"services/{other}") for used in imports(APP / "services" / name / "service.py"))}
        for name in SERVICES
    }
    assert graph["bookings"] == {"catalog", "scheduling", "settings"}  # check it detects
    TopologicalSorter(graph).prepare()


def test_shared_code_knows_no_service():
    for path in (APP / "shared").glob("*.py"):
        assert not [name for name in imports(path) if name.startswith("services")], path.name
