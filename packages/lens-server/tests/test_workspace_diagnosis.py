from pathlib import Path
from shutil import copytree
from time import monotonic, sleep

from fastapi.testclient import TestClient
from lens_core.models import Snapshot
from lens_server.app import create_app
from lens_server.store import SnapshotStore
from lens_server.workspace import WorkspaceService


def test_qos_advisor_scopes_role_and_source_patch_to_the_selected_graph(
    tmp_path: Path,
) -> None:
    fixture = Path(__file__).resolve().parents[3] / "fixtures/ws_qos_advisor"
    reader = tmp_path / "reader.py"
    source = (fixture / "reader.py").read_bytes()
    reader.write_bytes(source)
    store = SnapshotStore()
    capture = Snapshot.model_validate_json(
        (fixture / "jazzy-fastrtps-before.json").read_bytes()
    )
    store.record(capture)
    origin = "http://127.0.0.1"
    with TestClient(
        create_app(workspace=WorkspaceService(tmp_path), store=store),
        base_url=origin,
        client=("127.0.0.1", 12345),
    ) as client:
        advice = client.get("/api/v1/qos/lab/state").json()["advice"]
        assert advice["role"] == "state"
        assert advice["profile"]["reliability"] == "reliable"
        manual = client.get("/api/v1/qos/lab/state?role=latched").json()["advice"]
        assert manual["manual"] and manual["profile"]["durability"] == "transient_local"
        route = "/api/v1/workspace/qos/preview"
        body = {"topic": "/lab/state", "subscriber": "/lab/reader"}
        assert client.post(route, json=body).status_code == 403
        headers = {"Origin": origin}
        response = client.post(route, json=body, headers=headers)
        assert response.status_code == 200, response.text
        assert response.headers["cache-control"] == "no-store"
        assert response.json()["files"] == ["reader.py"]
        assert (
            "+                reliability=Reliability.BEST_EFFORT,"
            in response.json()["diff"]
        )
        assert (
            client.post(f"{route}?source=other", json=body, headers=headers).status_code
            == 503
        )
        store.record(
            Snapshot.model_validate_json(
                (fixture / "jazzy-fastrtps-after.json").read_bytes()
            )
        )
        assert client.post(route, json=body, headers=headers).status_code == 409
    assert reader.read_bytes() == source and not (tmp_path / ".lens").exists()


def test_workspace_diagnosis_reports_source_locations_without_changes() -> None:
    root = Path(__file__).resolve().parents[3] / "fixtures/ws_launch_params"
    before = {path: path.read_bytes() for path in root.rglob("*") if path.is_file()}
    with TestClient(create_app(workspace=WorkspaceService(root))) as client:
        route = "/api/v1/workspace/diagnose"
        assert (
            client.post(
                route, headers={"Origin": "https://external.example"}
            ).status_code
            == 403
        )
        response = client.post(route, headers={"Origin": "http://testserver"})
    assert response.status_code == 200
    result = response.json()
    assert result["total_diagnostics"] == 2
    assert result["total_issues"] == 0
    missing, stale = result["diagnostics"]
    assert (missing["code"], missing["severity"]) == ("DEP-008", "error")
    assert (stale["code"], stale["severity"]) == ("DEP-010", "warning")
    assert (stale["path"], stale["line"], stale["col"]) == (
        "parameter_launch_fixture/config/stale_scope.yaml",
        1,
        1,
    )
    assert {
        path: path.read_bytes() for path in root.rglob("*") if path.is_file()
    } == before


def test_workspace_observes_source_creation_replacement_and_deletion(
    tmp_path: Path,
) -> None:
    path = tmp_path / "monitor.py"
    service = WorkspaceService(tmp_path)
    with TestClient(create_app(workspace=service)) as client:
        overview = "/api/v1/workspace"
        code_graph = f"{overview}/codegraph"

        def wait_for_revision(previous: int) -> dict:
            deadline = monotonic() + 5
            while monotonic() < deadline:
                result = client.get(overview).json()
                if result["revision"] > previous:
                    return result
                sleep(0.025)
            raise AssertionError("The workspace revision did not change")

        initial = client.get(overview).json()["revision"]
        path.write_text(
            "from rclpy.node import Node\nNode('first')\n", encoding="utf-8"
        )
        created = wait_for_revision(initial)
        assert created["files"] == 1
        assert client.get(code_graph).json()["entities"][0]["resolved_name"] == "first"

        staging = tmp_path / "edit.tmp"
        staging.write_text(
            "from rclpy.node import Node\nNode('edited')\n", encoding="utf-8"
        )
        staging.replace(path)
        edited = wait_for_revision(created["revision"])
        assert edited["files"] == 1
        assert client.get(code_graph).json()["entities"][0]["resolved_name"] == "edited"

        path.unlink()
        removed = wait_for_revision(edited["revision"])
        assert removed["files"] == 0
        assert client.get(code_graph).json()["entities"] == []


def test_workspace_diff_links_loopback_source_to_the_indexed_revision(
    tmp_path: Path,
) -> None:
    fixtures = Path(__file__).resolve().parents[3] / "fixtures"
    root = tmp_path / "workspace"
    copytree(fixtures / "ws_faults", root)
    snapshot = Snapshot.model_validate_json(
        (fixtures / "snapshots/jazzy-fastrtps-qos_001.json").read_bytes()
    )
    store = SnapshotStore()
    store.record(snapshot)
    workspace = WorkspaceService(root)
    prefix = "/api/v1/workspace"
    origin = "http://127.0.0.1"
    with TestClient(
        create_app(workspace=workspace, store=store),
        base_url=origin,
        client=("127.0.0.1", 12345),
    ) as client:
        overview = client.get(prefix).json()
        assert overview["source_preview"]
        comparison = client.get(f"{prefix}/diff").json()
        match = comparison["matches"][0]
        assert match == {
            "code": {"file": "QOS-001/fault.cpp", "line": 11, "col": 25},
            "runtime_fqn": "/fixture_qos_publisher",
            "method": "name",
            "score": 1.0,
        }
        location = {**match["code"], "revision": overview["revision"]}
        route = f"{prefix}/source"
        assert client.post(route, json=location).status_code == 403
        response = client.post(route, json=location, headers={"Origin": origin})
        assert response.status_code == 200
        assert response.headers["cache-control"] == "no-store"
        source = response.json()
        assert len(source["lines"]) == 9
        assert (
            'Node>("fixture_qos_publisher")'
            in source["lines"][11 - source["first_line"]]
        )
        assert (
            client.post(
                route,
                json={**location, "file": "QOS-001/package.xml"},
                headers={"Origin": origin},
            ).status_code
            == 404
        )
        file = root / location["file"]
        file.write_bytes(file.read_bytes() + b"\n// updated\n")
        client.post(f"{prefix}/scan", headers={"Origin": origin}).raise_for_status()
        assert (
            client.post(route, json=location, headers={"Origin": origin}).status_code
            == 409
        )


def test_dependency_fix_preview_requires_local_origin_and_current_anchor(
    tmp_path: Path,
) -> None:
    root = tmp_path / "workspace"
    fixtures = Path(__file__).resolve().parents[3] / "fixtures"
    copytree(fixtures / "ws_dep_checks", root)
    manifest = root / "broken_interfaces/package.xml"
    original = manifest.read_bytes()
    origin = "http://127.0.0.1"
    route = "/api/v1/workspace/fix/preview"
    request = {
        "code": "DEP-004",
        "file": "broken_interfaces/CMakeLists.txt",
        "line": 4,
        "col": 1,
    }
    with TestClient(
        create_app(workspace=WorkspaceService(root)),
        base_url=origin,
        client=("127.0.0.1", 12345),
    ) as client:
        assert client.post(route, json=request).status_code == 403
        response = client.post(route, json=request, headers={"Origin": origin})
        assert response.status_code == 200
        result = response.json()
        assert result["files"] == ["broken_interfaces/package.xml"]
        assert "<build_depend>healthy_interfaces</build_depend>" in result["diff"]
        assert response.headers["cache-control"] == "no-store"
        assert (
            client.post(
                route, json={**request, "line": 2}, headers={"Origin": origin}
            ).status_code
            == 409
        )
    assert manifest.read_bytes() == original
