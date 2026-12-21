"""Fixed ROS image and file choices for infrastructure scaffolds."""

from typing import Literal

from .authoring import PatchSafetyError

ScaffoldDistro = Literal["humble", "jazzy", "lyrical"]

# Docker Official Images OCI index digests reviewed in docs/OSS_RESEARCH.md.
_ROS_IMAGE_DIGESTS = {
    "humble": "a18afd4a42ad603579d03b9012385dfeaf2e848423f0a6c41699766e7849c86c",
    "jazzy": "5147d3ae250ce754afd399f6bfec15b33dd4e473ca357e30432a3182031bfad6",
    "lyrical": "c69a7a39142b0a19c8cc5e80a35e9087e2ae46080dfa0a59961ff72287fdc5f6",
}
_TEMPLATE_FILES = {
    "dockerfile": {"Dockerfile": "workspace.Dockerfile.j2"},
    "devcontainer": {
        ".devcontainer/Dockerfile": "workspace.Dockerfile.j2",
        ".devcontainer/devcontainer.json": "devcontainer.json.j2",
    },
    "github_ci": {".github/workflows/ros2-build.yml": "ros2-build.yml.j2"},
}
INFRASTRUCTURE_TEMPLATES = frozenset(_TEMPLATE_FILES)


def infrastructure_templates(
    template: str, distro: str | None
) -> tuple[dict[str, str], dict[str, str]]:
    selected = "jazzy" if distro is None else distro
    if selected not in _ROS_IMAGE_DIGESTS:
        raise PatchSafetyError(
            "Choose humble, jazzy, or lyrical for ROS infrastructure"
        )
    digest = _ROS_IMAGE_DIGESTS[selected]
    return _TEMPLATE_FILES[template], {
        "ros_image": f"ros:{selected}-ros-base@sha256:{digest}"
    }
