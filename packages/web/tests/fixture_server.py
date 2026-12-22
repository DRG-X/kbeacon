"""Start the private dashboard against a recorded ROS test fixture."""

import os
import runpy
import shutil
from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Literal, cast

import uvicorn
from lens_core.models import Snapshot, Topic
from lens_server.app import create_app
from lens_server.bags import BagService
from lens_server.store import SnapshotStore
from lens_server.workspace import WorkspaceService
from lens_workspace.scaffold_provider import ScaffoldProviderRequest


class FixtureScaffoldProvider:
    maximum_turn_cost_microusd = 0

    def complete(self, request: ScaffoldProviderRequest) -> object:
        if request.prompt != 'Set heartbeat text to status "ready".':
            return {}
        return {
            "template": "node_py",
            "package_name": "browser_provider_probe",
            "heartbeat_text": 'status "ready"',
        }


fixture = Path("fixtures/snapshots/jazzy-fastrtps-qos_001.json")
snapshot = Snapshot.model_validate_json(fixture.read_text())
store = SnapshotStore()
if os.environ.get("ROSLENS_CAPTURE") == "1":
    nav = Snapshot.model_validate_json(
        Path("fixtures/doctor_corpus/nav2.snapshot.json").read_bytes()
    )
    store.record(nav.model_copy(update={"ts": snapshot.ts - timedelta(seconds=3)}))
healthy = Snapshot.model_validate_json(
    fixture.with_name("jazzy-fastrtps-healthy.json").read_bytes()
)
store.record(healthy.model_copy(update={"ts": snapshot.ts - timedelta(seconds=2)}))
advisor = Path("fixtures/ws_qos_advisor/jazzy-fastrtps-before.json")
qos_snapshot = Snapshot.model_validate_json(advisor.read_bytes())
qos_snapshot.ts = snapshot.ts - timedelta(seconds=1)
qos_snapshot.topics = [Topic(name="/lab/state", types=["std_msgs/msg/String"])]
store.record(qos_snapshot)
for index in range(3):
    # Replay the captured state through all three finding hysteresis samples.
    store.record(
        snapshot.model_copy(update={"ts": snapshot.ts + timedelta(milliseconds=index)})
    )

with TemporaryDirectory(prefix="roslens-browser-fixtures-") as directory:
    root = Path(directory)
    fixtures = runpy.run_path("fixtures/bags/generate.py")
    fixtures["generate"](root / "recordings")
    if os.environ.get("ROSLENS_BAG_VOLUME") == "1":
        fixtures["generate_dense_plot"](root / "recordings" / "dense-plot.mcap")
    bags = BagService(root / "recordings", root / "cache")
    workspace = root / "workspace"
    shutil.copytree("fixtures/ws_faults", workspace)
    shutil.copyfile("fixtures/ws_qos_advisor/reader.py", workspace / "reader.py")
    shutil.copytree("fixtures/ws_dep_checks", workspace, dirs_exist_ok=True)
    shutil.copytree(
        "fixtures/ws_launch_params/parameter_launch_fixture",
        workspace / "parameter_launch_fixture",
    )
    shutil.copytree("fixtures/ws_launch_xml", workspace / "launch_xml")
    shutil.copytree("fixtures/ws_launch_yaml", workspace / "launch_yaml")
    (workspace / ".lens").mkdir(exist_ok=True)
    (workspace / ".lens/notes.md").write_text(
        "The fixture uses a separate DDS domain.\n<script>fixture()</script>\n",
        encoding="utf-8",
    )
    (workspace / ".clang-format").write_text("BasedOnStyle: LLVM\n", encoding="utf-8")
    (workspace / "TF-003" / "legacy.cpp").write_text(
        "#include <tf2_geometry_msgs/tf2_geometry_msgs.h>\n", encoding="utf-8"
    )
    generation_distro = os.environ.get("ROSLENS_DASHBOARD_GENERATION_DISTRO")
    if generation_distro not in {None, "humble", "jazzy", "lyrical"}:
        raise ValueError("Unsupported browser verification ROS distribution")
    app = create_app(
        store=store,
        ui_directory=Path("packages/web/dist"),
        bags=bags,
        workspace=WorkspaceService(
            workspace,
            enable_writes=True,
            generation_provider=FixtureScaffoldProvider()
            if os.environ.get("ROSLENS_DASHBOARD_PROVIDER") == "1"
            else None,
            generation_distro=cast(
                Literal["humble", "jazzy", "lyrical"] | None, generation_distro
            ),
        ),
    )
    uvicorn.run(
        app,
        host="127.0.0.1",
        port=int(os.environ["ROSLENS_DASHBOARD_TEST_PORT"]),
        log_level="warning",
    )
