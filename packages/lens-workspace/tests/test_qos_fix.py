from datetime import datetime, timezone
from pathlib import Path

import pytest
from lens_core.models import Endpoint, Node, QoS, Snapshot
from lens_workspace import compare_runtime, extract_code_graph, scan_workspace
from lens_workspace.authoring import PatchConflictError, apply_preview, undo_patch
from lens_workspace.qos_fix import preview_qos_fix

SUBSCRIBER = "/lab/reader"
TOPIC = "/lab/state"
MESSAGE = "std_msgs/msg/String"
SOURCE = (
    Path(__file__).resolve().parents[3] / "fixtures/ws_qos_advisor/reader.py"
).read_text(encoding="utf-8")
FIXTURES = Path(__file__).resolve().parents[3] / "fixtures"
CPP_SOURCE = (FIXTURES / "ws_faults/QOS-001/fault.cpp").read_bytes()
CPP_TOPIC = "/fixture_qos"
CPP_SUBSCRIBER = "/fixture_qos_subscriber"


def _snapshot() -> Snapshot:
    subscription = Endpoint(
        node_fqn=SUBSCRIBER,
        topic=TOPIC,
        type=MESSAGE,
        kind="sub",
        gid="subscriber",
        qos=QoS(
            reliability="reliable",
            durability="transient_local",
            history="keep_last",
            depth=16,
        ),
    )
    publisher = subscription.model_copy(
        update={
            "node_fqn": "/writer",
            "kind": "pub",
            "gid": "publisher",
            "qos": subscription.qos.model_copy(update={"reliability": "best_effort"}),
        }
    )
    return Snapshot(
        source_id="fixture",
        ts=datetime.now(timezone.utc),
        ros_distro="jazzy",
        rmw="rmw_fastrtps_cpp",
        domain_id=0,
        nodes=[
            Node(
                fqn=SUBSCRIBER,
                name="reader",
                namespace="/lab",
                endpoints=[subscription],
            ),
            Node(fqn="/writer", name="writer", namespace="/", endpoints=[publisher]),
        ],
    )


def test_preview_changes_only_the_reliability_token(tmp_path: Path) -> None:
    source = tmp_path / "reader.py"
    original = (
        SOURCE.replace("depth=16,", "depth=16,  # déjà vu")
        .replace("\n", "\r\n")
        .encode("utf-8")
    )
    source.write_bytes(original)
    source.chmod(0o640)
    preview = preview_qos_fix(scan_workspace(tmp_path), _snapshot(), TOPIC, SUBSCRIBER)
    assert [change.path for change in preview.files] == ["reader.py"]
    assert "-                reliability=Reliability.RELIABLE," in preview.diff
    assert "+                reliability=Reliability.BEST_EFFORT," in preview.diff
    assert source.read_bytes() == original
    assert not (tmp_path / ".lens").exists()

    receipt = apply_preview(preview, expected_digest=preview.digest)
    assert source.read_bytes() == original.replace(
        b"Reliability.RELIABLE", b"Reliability.BEST_EFFORT"
    )
    assert source.stat().st_mode & 0o777 == 0o640
    undo_patch(tmp_path, receipt)
    assert source.read_bytes() == original


@pytest.mark.parametrize(
    ("before", "after"),
    [
        ('namespace="/lab"', 'namespace="/other"'),
        ('"state"', "unknown_topic"),
        ("Reliability.RELIABLE", "reliability_setting"),
        ("depth=16", "depth=10"),
        ("Profile(", "profile_factory("),
        (
            "                depth=16,",
            "                depth=16,\n                **options,",
        ),
        (
            "            ),\n        )",
            "            ),\n            qos_overriding_options=options,\n        )",
        ),
        (
            "class Reader(Node):",
            "class Reader(Node):\n    create_subscription = another_api",
        ),
        ("from std_msgs.msg", "from another_module import *\nfrom std_msgs.msg"),
        (
            "    def read",
            "        self.create_subscription(String, topic, self.read, 10)\n\n    def read",
        ),
    ],
)
def test_preview_rejects_ambiguous_or_disagreeing_source(
    tmp_path: Path, before: str, after: str
) -> None:
    source = tmp_path / "reader.py"
    source.write_text(SOURCE.replace(before, after), encoding="utf-8")

    with pytest.raises(PatchConflictError):
        preview_qos_fix(scan_workspace(tmp_path), _snapshot(), TOPIC, SUBSCRIBER)


def test_preview_rejects_competing_source_sites(tmp_path: Path) -> None:
    (tmp_path / "reader.py").write_text(SOURCE, encoding="utf-8")
    (tmp_path / "another_reader.py").write_text(SOURCE, encoding="utf-8")

    with pytest.raises(PatchConflictError):
        preview_qos_fix(scan_workspace(tmp_path), _snapshot(), TOPIC, SUBSCRIBER)


@pytest.mark.parametrize(
    "change", ["publisher_reliable", "publisher_wrong_type", "duplicate_sub"]
)
def test_preview_requires_a_unique_observed_subscriber_with_incompatible_offer(
    tmp_path: Path, change: str
) -> None:
    (tmp_path / "reader.py").write_text(SOURCE, encoding="utf-8")
    snapshot = _snapshot()
    if change == "publisher_reliable":
        snapshot.nodes[1].endpoints[0].qos.reliability = "reliable"
    elif change == "publisher_wrong_type":
        snapshot.nodes[1].endpoints[0].type = "std_msgs/msg/Bool"
    else:
        endpoint = snapshot.nodes[0].endpoints[0]
        snapshot.nodes[0].endpoints.append(
            endpoint.model_copy(update={"gid": "second"})
        )

    with pytest.raises(PatchConflictError):
        preview_qos_fix(scan_workspace(tmp_path), snapshot, TOPIC, SUBSCRIBER)


def test_preview_is_stale_after_changing_the_source(tmp_path: Path) -> None:
    source = tmp_path / "reader.py"
    source.write_text(SOURCE, encoding="utf-8")
    preview = preview_qos_fix(scan_workspace(tmp_path), _snapshot(), TOPIC, SUBSCRIBER)
    source.write_text(SOURCE + "\n# edit during review\n", encoding="utf-8")

    with pytest.raises(PatchConflictError):
        apply_preview(preview, expected_digest=preview.digest)


def test_preview_requires_a_single_policy_change_to_enable_a_link(
    tmp_path: Path,
) -> None:
    (tmp_path / "reader.py").write_text(SOURCE, encoding="utf-8")
    snapshot = _snapshot()
    publisher = snapshot.nodes[1].endpoints[0]
    publisher.qos.durability = "volatile"
    with pytest.raises(
        PatchConflictError, match=r"block the connection \(durability\)"
    ):
        preview_qos_fix(scan_workspace(tmp_path), snapshot, TOPIC, SUBSCRIBER)

    snapshot.nodes[1].endpoints.append(
        publisher.model_copy(
            update={
                "gid": "second-publisher",
                "qos": publisher.qos.model_copy(
                    update={"durability": "transient_local"}
                ),
            }
        )
    )
    preview = preview_qos_fix(scan_workspace(tmp_path), snapshot, TOPIC, SUBSCRIBER)
    assert "+                reliability=Reliability.BEST_EFFORT," in preview.diff


def _cpp_snapshot() -> Snapshot:
    return Snapshot.model_validate_json(
        (FIXTURES / "snapshots/jazzy-fastrtps-qos_001.json").read_bytes()
    )


@pytest.mark.parametrize(
    "qos",
    [
        b"rclcpp::QoS(10).reliable()",
        b"rclcpp::QoS(10).durability_volatile().reliable()",
        b"rclcpp::QoS(10).reliable().durability_volatile()",
    ],
)
def test_cpp_preview_applies_to_unique_local_node_and_keeps_other_policies(
    tmp_path: Path, qos: bytes
) -> None:
    source = tmp_path / "fault.cpp"
    original = CPP_SOURCE.replace(b"rclcpp::QoS(10).reliable()", qos)
    source.write_bytes(original)
    workspace = scan_workspace(tmp_path)
    snapshot = _cpp_snapshot()
    preview = preview_qos_fix(workspace, snapshot, CPP_TOPIC, CPP_SUBSCRIBER)
    assert [change.path for change in preview.files] == ["fault.cpp"]
    assert source.read_bytes() == original
    assert not (tmp_path / ".lens").exists()

    receipt = apply_preview(preview, expected_digest=preview.digest)
    assert source.read_bytes() == original.replace(
        qos, qos.replace(b".reliable()", b".best_effort()")
    )
    differences = compare_runtime(
        extract_code_graph(scan_workspace(tmp_path)), snapshot
    ).mismatches
    (mismatch,) = [item for item in differences if item.field == "qos.reliability"]
    assert (
        mismatch.runtime_fqn,
        mismatch.file,
        mismatch.line,
        mismatch.expected,
        mismatch.observed,
    ) == (CPP_SUBSCRIBER, "fault.cpp", 15, "best_effort", ("reliable",))
    undo_patch(tmp_path, receipt)
    assert source.read_bytes() == original


@pytest.mark.parametrize(
    ("before", "after"),
    [
        (b"rclcpp::QoS(10).reliable()", b"rclcpp::QoS(10)"),
        (b"rclcpp::QoS(10).reliable()", b"rclcpp::QoS(queue_size).reliable()"),
        (b"rclcpp::QoS(10).reliable()", b"other::QoS(10).reliable()"),
        (b"rclcpp::QoS(10).reliable()", b"rclcpp::QoS(10).best_effort().reliable()"),
        (b"rclcpp::QoS(10).reliable()", b"rclcpp::QoS(10).reliable().reliable()"),
        (
            b"rclcpp::QoS(10).reliable()",
            b"rclcpp::QoS(10).reliable().transient_local()",
        ),
        (b"rclcpp::QoS(10).reliable()", b"profile"),
        (
            b"[](std_msgs::msg::String::ConstSharedPtr) {});",
            b"[](std_msgs::msg::String::ConstSharedPtr) {}, options);",
        ),
        (
            b"  auto subscriber =",
            b"  subscriber_node = publisher_node;\n  auto subscriber =",
        ),
        (
            b"  auto subscriber =",
            b"  auto & alias = subscriber_node;\n  auto subscriber =",
        ),
        (
            b"  executor.spin();",
            b"  auto alias = subscriber_node;\n  create_another_subscription(alias);\n  executor.spin();",
        ),
        (
            b"  auto subscriber =",
            b"  subscriber_node->create_subscription<std_msgs::msg::String>("
            b"dynamic_topic, rclcpp::QoS(10), [] (auto) {});\n  auto subscriber =",
        ),
        (b"#include <chrono>", b"#define reliable() other()\n#include <chrono>"),
    ],
)
def test_cpp_preview_leaves_unsupported_or_conflicting_sites_for_review(
    tmp_path: Path, before: bytes, after: bytes
) -> None:
    assert before in CPP_SOURCE
    (tmp_path / "fault.cpp").write_bytes(CPP_SOURCE.replace(before, after, 1))

    with pytest.raises(PatchConflictError):
        preview_qos_fix(
            scan_workspace(tmp_path), _cpp_snapshot(), CPP_TOPIC, CPP_SUBSCRIBER
        )
