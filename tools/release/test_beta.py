"""The beta workflow must stay in rehearsal mode unless explicitly approved."""

from pathlib import Path

import pytest
import yaml
from notes import notes

ROOT = Path(__file__).resolve().parents[2]


def test_release_notes():
    assert (
        notes("## Unreleased\n- new\n## Older\n- old", "0.1.0").splitlines()[2]
        == "- new"
    )
    assert "stable" in notes("## Unreleased\n- next\n## 0.1.0\n- stable", "0.1.0")
    with pytest.raises(ValueError):
        notes("# Empty", "0.1.0")
    with pytest.raises(ValueError):
        notes("## Unreleased\n- changes", "0.2.0")


def test_release_requires_protected_tag_and_image_clearance():
    document = yaml.load(
        (ROOT / ".github/workflows/release-candidate.yml").read_text(),
        Loader=yaml.BaseLoader,
    )
    jobs = document["jobs"]
    assert document["on"]["push"]["tags"] == ["v*"]
    assert jobs["candidate"]["needs"] == "install"
    assert jobs["testpypi"]["needs"] == ["candidate", "dependency-audit"]
    assert jobs["dependency-audit"]["if"] == jobs["install"]["if"]
    assert (
        document["on"]["workflow_dispatch"]["inputs"]["retain_review_evidence"][
            "default"
        ]
        == "false"
    )
    review = next(
        step
        for step in jobs["candidate"]["steps"]
        if step.get("name") == "Retain private review evidence"
    )
    visibility = next(
        step
        for step in jobs["candidate"]["steps"]
        if step.get("id") == "review-visibility"
    )
    assert "github.event_name == 'workflow_dispatch'" in visibility["if"]
    assert "inputs.retain_review_evidence" in visibility["if"]
    assert 'gh api "repos/$GITHUB_REPOSITORY" --jq' in visibility["run"]
    assert '[[ "$visibility" != private ]]' in visibility["run"]
    assert review["if"] == "steps.review-visibility.outputs.allowed == 'true'"
    assert review["with"]["name"] == "review-${{ matrix.arch }}"
    assert jobs["publish"]["needs"] == "testpypi"
    assert jobs["testpypi"]["environment"] == "testpypi"
    assert jobs["publish"]["environment"] == "production"
    guards = [
        jobs["candidate"]["steps"][-1]["if"],
        jobs["testpypi"]["if"],
        jobs["publish"]["if"],
    ]
    for guard in guards:
        assert "github.event_name == 'push'" in guard
        assert "github.ref == 'refs/tags/v0.1.0'" in guard
        assert "vars.RELEASE_SHA == github.sha" in guard
        assert "vars.IMAGE_SOURCE_REVIEW_SHA == github.sha" in guard
        assert "||" not in guard
    lanes = jobs["install"]["strategy"]["matrix"]["include"]
    assert {lane["distro"] for lane in lanes} == {"humble", "jazzy", "lyrical"}
    assert {
        lane["arch"] for lane in jobs["candidate"]["strategy"]["matrix"]["include"]
    } == {"amd64", "arm64"}
