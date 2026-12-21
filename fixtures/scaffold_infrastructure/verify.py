"""Exercise the reviewed infrastructure templates with an already installed image."""

import argparse
import json
import os
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

import yaml
from lens_workspace.authoring import apply_preview, preview_changes
from lens_workspace.authoring_scaffold import ScaffoldSpec, render_scaffold


def verify_devcontainer(workspace: Path, cli: str, distro: str) -> None:
    options = ["--workspace-folder", str(workspace)]
    result = subprocess.run(
        [cli, "up", *options],
        check=True,
        stdout=subprocess.PIPE,
        text=True,
        timeout=600,
    )
    container = json.loads(result.stdout)["containerId"]
    try:
        subprocess.run(
            [
                cli,
                "exec",
                *options,
                "bash",
                "-c",
                """set -eo pipefail
id
test "$(id -un)" = ros
test "$(id -u)" != 0
test "$2" = 0 || test "$(id -u)" = "$2"
test "$PWD" = /workspace
test "$ROS_DISTRO" = "$1"
test -r src/smoke_sensor/package.xml
probe=$(mktemp -p /workspace .roslens-test-XXXXXX)
rm -- "$probe"
source "/opt/ros/$ROS_DISTRO/setup.bash"
cd "$(mktemp -d)"
colcon build --merge-install --base-paths /workspace/src
colcon test --merge-install --base-paths /workspace/src
colcon test-result --verbose
test -x install/lib/smoke_sensor/smoke_sensor
""",
                "verify-devcontainer",
                distro,
                str(os.getuid()),
            ],
            check=True,
            timeout=240,
        )
    finally:
        subprocess.run(
            ["docker", "rm", "--force", "--", container], check=True, timeout=30
        )


def verify(distro: str, devcontainer_cli: str | None = None) -> None:
    with TemporaryDirectory(prefix="roslens-infrastructure-") as scratch:
        workspace = Path(scratch)
        files = render_scaffold(ScaffoldSpec("node_py", "smoke_sensor"))
        for template in ("dockerfile", "devcontainer", "github_ci"):
            files.update(
                render_scaffold(ScaffoldSpec(template, "cell_demo", distro=distro))
            )
        preview = preview_changes(workspace, files)
        apply_preview(preview, expected_digest=preview.digest)

        devcontainer = json.loads(files[".devcontainer/devcontainer.json"])
        dockerfile = workspace / ".devcontainer" / devcontainer["build"]["dockerfile"]
        if dockerfile.read_bytes() != files["Dockerfile"]:
            raise RuntimeError("The standalone and Dev Container Dockerfiles differ")
        workflow = yaml.safe_load(files[".github/workflows/ros2-build.yml"])
        build = workflow["jobs"]["build-and-test"]["steps"][1]
        image = build["env"]["ROS_IMAGE"]
        subprocess.run(
            ["docker", "image", "inspect", image],
            check=True,
            timeout=10,
            stdout=subprocess.DEVNULL,
        )

        tag = f"roslens-infrastructure-test:{uuid4().hex}"
        try:
            subprocess.run(
                [
                    "docker",
                    "build",
                    "--pull=false",
                    "--network",
                    "none",
                    "--rm",
                    "--tag",
                    tag,
                    str(dockerfile.parent),
                ],
                check=True,
                timeout=600,
            )
            subprocess.run(
                [
                    "docker",
                    "run",
                    "--rm",
                    "--pull",
                    "never",
                    "--network",
                    "none",
                    "--read-only",
                    *devcontainer["runArgs"],
                    tag,
                    "bash",
                    "-c",
                    'set -e; test "$(id -un)" = ros; test "$(pwd)" = /workspace; '
                    'test -n "$AMENT_PREFIX_PATH"; command -v ros2',
                ],
                check=True,
                timeout=90,
            )
            environment = {
                **os.environ,
                "GITHUB_WORKSPACE": str(workspace),
                "ROS_IMAGE": image,
            }
            subprocess.run(
                ["bash", "-c", build["run"]], env=environment, check=True, timeout=240
            )
        finally:
            subprocess.run(
                ["docker", "image", "rm", tag],
                check=False,
                timeout=30,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        if devcontainer_cli is not None:
            verify_devcontainer(workspace, devcontainer_cli, distro)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "distro", choices=("humble", "jazzy", "lyrical"), default="jazzy", nargs="?"
    )
    parser.add_argument(
        "--devcontainer-cli", help="also check a disposable Dev Container"
    )
    args = parser.parse_args()
    verify(args.distro, args.devcontainer_cli)
