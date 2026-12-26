"""Permissions and trust boundaries for the workflows shipped with RosLens."""

import re
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[3]
WORKFLOWS = sorted((ROOT / ".github/workflows").glob("*.y*ml"))


def read(path: Path) -> dict:
    return yaml.load(path.read_text(), Loader=yaml.BaseLoader)


@pytest.mark.parametrize("path", WORKFLOWS, ids=lambda path: path.name)
def test_workflow_safety(path: Path) -> None:
    document = read(path)
    events = document["on"]
    assert "pull_request_target" not in events
    assert "github.event.repository.private" not in path.read_text()
    if "pull_request" in events:
        assert not re.search(r"\$\{\{[^}]*\bsecrets\b", path.read_text(), re.I)
    for job in document["jobs"].values():
        if "pull_request" in events:
            permissions = job.get("permissions", document.get("permissions"))
            assert isinstance(permissions, dict)
            assert all(value in ("read", "none") for value in permissions.values())
            assert "secrets" not in job
            assert "environment" not in job
        for step in job.get("steps", []):
            action = step.get("uses", "")
            if action and not action.startswith("./"):
                assert re.fullmatch(r"[\w./-]+@[0-9a-f]{40}", action)
            if action.startswith("actions/checkout@"):
                assert step["with"]["persist-credentials"] == "false"


def test_main_and_forks_run_the_full_matrix() -> None:
    workflow = read(ROOT / ".github/workflows/quickstart-smoke.yml")
    assert workflow["on"]["pull_request"]["branches"] == ["main"]
    assert workflow["on"]["push"]["branches"] == [
        "main",
        "launch/kbeacon-qualification",
    ]
    jobs = workflow["jobs"]
    assert "if" not in jobs["quickstart-smoke"]
    assert "if" not in jobs["ros-matrix"]
    assert jobs["ros-matrix"]["strategy"]["matrix"]["distro"] == [
        "humble",
        "jazzy",
        "lyrical",
    ]


def test_comments_require_explicit_dispatch_on_the_trusted_branch() -> None:
    sample = read(ROOT / ".github/workflows/hosted-regression-sample.yml")
    assert set(sample["on"]) == {"workflow_dispatch"}
    assert (
        sample["jobs"]["regression-sample"]["if"] == "github.ref == 'refs/heads/main'"
    )
    action = read(ROOT / "packages/lens-ci/action.yml")
    assert action["inputs"]["comment"]["default"] == "false"
    comment = action["runs"]["steps"][1]
    assert "inputs.comment == 'true'" in comment["if"]
    assert "github.event_name == 'workflow_dispatch'" in comment["if"]
    assert "github.event.repository.default_branch" in comment["if"]
