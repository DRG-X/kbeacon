from hashlib import sha256
from pathlib import Path

import pytest
from lens_workspace.authoring import PatchSafetyError, apply_preview, preview_changes
from lens_workspace.authoring_scaffold import ScaffoldSpec, render_scaffold


def test_launch_test_matches_reviewed_output(tmp_path: Path) -> None:
    files = render_scaffold(
        ScaffoldSpec(
            "launch_test", "sensor_tools", node_name="ping", namespace="/bench/checks"
        )
    )
    [(path, content)] = files.items()
    assert path == "src/sensor_tools/test/test_ping_launch.py"
    assert sha256(content).hexdigest() == (
        "c9ad14d313c6702c9a9c6ab6e34c5d02b079072119bf2ad0ae53043a63a0e85c"
    )
    destination = tmp_path / path
    preview = preview_changes(tmp_path, files)
    assert not destination.exists()
    apply_preview(preview, expected_digest=preview.digest)
    assert destination.read_bytes() == content


def test_launch_test_defaults_and_root_level_path() -> None:
    [(path, content)] = render_scaffold(
        ScaffoldSpec("launch_test", "sample", directory="", namespace="/")
    ).items()
    assert path == "sample/test/test_sample_launch.py"
    assert b"NODE_NAME = 'sample'" in content
    assert b"NODE_NAMESPACE = '/'" in content


@pytest.mark.parametrize(
    "spec",
    [
        ScaffoldSpec("launch_test", "sample", directory="../other"),
        ScaffoldSpec("launch_test", "sample", namespace="/robot/'"),
        ScaffoldSpec("launch_test", "sample", node_name="unsafe;command"),
    ],
)
def test_launch_test_rejects_invalid_inputs(spec: ScaffoldSpec) -> None:
    with pytest.raises(PatchSafetyError):
        render_scaffold(spec)
