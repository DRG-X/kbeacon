import json
from hashlib import sha256
from pathlib import Path

import pytest
import yaml
from lens_workspace.authoring import (
    PatchSafetyError,
    apply_preview,
    preview_changes,
    undo_patch,
)
from lens_workspace.authoring_scaffold import ScaffoldSpec, render_scaffold


@pytest.mark.parametrize(
    ("template", "expected_paths", "checksum"),
    [
        (
            "dockerfile",
            {"Dockerfile"},
            "2ab36ef28072d92dbbf0533a0ba56955c9fb82fcd48c42887eb3abd49541a2fa",
        ),
        (
            "devcontainer",
            {".devcontainer/Dockerfile", ".devcontainer/devcontainer.json"},
            "e1471049630c16cd0b868ed50bf03585bb85009218a5c6e5bbaf91ccefafa90e",
        ),
        (
            "github_ci",
            {".github/workflows/ros2-build.yml"},
            "593b84648e4785463a74c3547abded6e9f25270fbdc8242ea6aa9c19fc3fd6a0",
        ),
    ],
)
def test_infrastructure_scaffolds_match_reviewed_root_output(
    template, expected_paths, checksum, tmp_path: Path
) -> None:
    files = render_scaffold(ScaffoldSpec(template, "cell_demo"))
    assert set(files) == expected_paths
    observed = sha256()
    for path, data in sorted(files.items()):
        observed.update(path.encode() + b"\x00" + data + b"\x00")
    assert observed.hexdigest() == checksum

    preview = preview_changes(tmp_path, files)
    assert not list(tmp_path.iterdir())
    token = apply_preview(preview, expected_digest=preview.digest)
    for path, data in files.items():
        assert (tmp_path / path).read_bytes() == data
    undo_patch(tmp_path, token)
    assert not any((tmp_path / path).exists() for path in files)


@pytest.mark.parametrize("distro", ["humble", "jazzy", "lyrical"])
def test_generated_devcontainer_and_workflow_use_same_fixed_ros_image(distro) -> None:
    prefix = "examples/cell"
    standalone = render_scaffold(ScaffoldSpec("dockerfile", "cell_demo", distro=distro))
    devcontainer = render_scaffold(
        ScaffoldSpec("devcontainer", "cell_demo", directory=prefix, distro=distro)
    )
    assert (
        devcontainer[f"{prefix}/.devcontainer/Dockerfile"] == standalone["Dockerfile"]
    )
    dockerfile = standalone["Dockerfile"].decode()
    assert "\nUSER ros\n" in dockerfile
    base = dockerfile.splitlines()[0].removeprefix("FROM ")
    image, digest = base.split("@sha256:")
    assert image == f"ros:{distro}-ros-base"
    assert len(bytes.fromhex(digest)) == 32

    config = json.loads(devcontainer[f"{prefix}/.devcontainer/devcontainer.json"])
    assert config["build"]["dockerfile"] == "Dockerfile"
    assert config["containerUser"] == config["remoteUser"] == "ros"
    assert config["updateRemoteUserUID"] is True
    assert config["workspaceFolder"] == "/workspace"
    assert config["runArgs"] == [
        "--init",
        "--cap-drop=ALL",
        "--security-opt=no-new-privileges",
    ]

    workflow = render_scaffold(
        ScaffoldSpec("github_ci", "cell_demo", directory="src", distro=distro)
    )
    document = yaml.load(
        workflow["src/.github/workflows/ros2-build.yml"], Loader=yaml.BaseLoader
    )
    assert set(document["on"]) == {"workflow_dispatch"}
    assert document["permissions"] == {"contents": "read"}
    job = document["jobs"]["build-and-test"]
    assert job["if"] == "vars.ROS2_CI_ALLOW_RUN == 'yes'"
    assert job["timeout-minutes"] == "10"
    checkout, build = job["steps"]
    assert checkout["uses"].startswith("actions/checkout@")
    assert len(bytes.fromhex(checkout["uses"].split("@")[1])) == 20
    assert checkout["with"]["persist-credentials"] == "false"
    assert build["env"] == {"ROS_IMAGE": base}
    assert "--network none" in build["run"]
    assert "--read-only" in build["run"]
    assert "$GITHUB_WORKSPACE/src,target=/source,readonly" in build["run"]


@pytest.mark.parametrize(
    "options",
    [
        {"directory": "../unconfined"},
        {"directory": ".git"},
        {"directory": ".env"},
        {"distro": "rolling"},
        {"distro": "jazzy\nRUN code"},
        {"node_name": "different_node"},
        {"namespace": "/unrelated"},
        {"period_ms": 20},
        {"language": "python"},
    ],
)
def test_rejects_unrelated_infrastructure_options(options) -> None:
    with pytest.raises(PatchSafetyError):
        render_scaffold(ScaffoldSpec("dockerfile", "cell_demo", **options))


def test_rejects_distro_for_node_scaffold() -> None:
    with pytest.raises(PatchSafetyError, match="only for infrastructure"):
        render_scaffold(ScaffoldSpec("node_py", "smoke_sensor", distro="jazzy"))
