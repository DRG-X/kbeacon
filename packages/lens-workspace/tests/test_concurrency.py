import shutil
from pathlib import Path

from lens_workspace import diagnose_workspace, scan_workspace

FIXTURES = Path(__file__).resolve().parents[3] / "fixtures/ws_concurrency"


def test_source_diagnostics_on_ros_callback_fixtures() -> None:
    report = diagnose_workspace(scan_workspace(FIXTURES))
    assert not report.issues
    expected = {
        "faulty_callbacks/fault_cases.py": [
            ("CONC-004", 27, 9, "warning"),
            ("CONC-002", 28, 19, "error"),
            ("CONC-003", 29, 13, "warning"),
            ("CONC-001", 30, 9, "error"),
            ("CONC-002", 31, 9, "error"),
            ("CONC-003", 32, 32, "warning"),
            ("CONC-005", 33, 9, "warning"),
        ],
        "faulty_cpp/cases.cpp": [
            ("CONC-004", 29, 7, "warning"),
            ("CONC-002", 30, 13, "error"),
            ("CONC-003", 31, 7, "warning"),
            ("CONC-001", 34, 5, "error"),
            ("CONC-005", 35, 5, "warning"),
        ],
    }
    assert {item.path for item in report.diagnostics} == set(expected)
    for path, anchors in expected.items():
        findings = [item for item in report.diagnostics if item.path == path]
        assert [
            (item.code, item.line, item.col, item.severity) for item in findings
        ] == anchors
        assert all(
            not item.repair
            and item.manifest_path == str(Path(path).parent / "package.xml")
            for item in findings
        )


def test_single_threaded_alias_and_default_group_use(tmp_path: Path) -> None:
    shutil.copyfile(
        FIXTURES / "healthy_callbacks/package.xml", tmp_path / "package.xml"
    )
    (tmp_path / "sample.py").write_text(
        """from rclpy import spin as start
from rclpy.callback_groups import ReentrantCallbackGroup
from rclpy.node import Node
from std_srvs.srv import Trigger

class Worker(Node):
    def __init__(self):
        self.group = ReentrantCallbackGroup()
        self.client = self.create_client(Trigger, 'trigger', callback_group=self.group)
        self.timer = self.create_timer(0.1, lambda: self.client.call(Trigger.Request()))

def main():
    start(Worker())
""",
        encoding="utf-8",
    )
    (row,) = diagnose_workspace(scan_workspace(tmp_path)).diagnostics
    assert (row.code, row.line, row.col) == ("CONC-001", 10, 53)
    assert "single-threaded executor" in row.detail


def test_uses_proven_ros_bindings_and_avoids_nested_worker_bodies(
    tmp_path: Path,
) -> None:
    shutil.copyfile(
        FIXTURES / "healthy_callbacks/package.xml", tmp_path / "package.xml"
    )
    (tmp_path / "sample.py").write_text(
        """import time
import threading
from rclpy.node import Node
from rclpy.executors import MultiThreadedExecutor

class Worker(Node):
    def __init__(self):
        self.client = self.create_client(Trigger, 'trigger', callback_group=factory())
        self.timer = self.create_timer(0.1, self.tick)

    def tick(self):
        def threaded():
            time.sleep(0.01)
            self.create_timer(1, lambda: None)
        threading.Thread(target=threaded).start()
        self.client.call(Trigger.Request())
        self.client.wait_for_service(timeout_sec=0.0)

class Custom:
    def tick(self):
        time.sleep(0.01)
        self.create_timer(1, lambda: None)

def main():
    worker = Worker()
    executor = MultiThreadedExecutor(num_threads=2)
    executor.add_node(worker)
    executor.spin()
""",
        encoding="utf-8",
    )
    assert not diagnose_workspace(scan_workspace(tmp_path)).diagnostics


def test_unparseable_callback_evidence_is_reported_without_findings(
    tmp_path: Path,
) -> None:
    shutil.copyfile(
        FIXTURES / "healthy_callbacks/package.xml", tmp_path / "package.xml"
    )
    (tmp_path / "bad.py").write_text("def", encoding="utf-8")
    (tmp_path / "bad.cpp").write_text("void func( {", encoding="utf-8")
    report = diagnose_workspace(scan_workspace(tmp_path))
    assert not report.diagnostics
    assert [(issue.path, issue.code) for issue in report.issues] == [
        ("bad.cpp", "unsupported_cpp"),
        ("bad.py", "unsupported_python"),
    ]
