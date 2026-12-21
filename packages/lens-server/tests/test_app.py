import asyncio
from datetime import datetime, timezone
from importlib.metadata import version

from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient, Response
from lens_core.models import ClockState, HostState, Snapshot, TfSnapshot
from lens_server.app import create_app


def get(app: FastAPI, path: str) -> Response:
    async def request() -> Response:
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            return await client.get(path)

    return asyncio.run(request())


def test_system_routes_are_available_without_ros() -> None:
    app = create_app()

    response = get(app, "/api/v1/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}

    response = get(app, "/api/v1/version")
    assert response.status_code == 200
    assert response.json() == {"version": version("lens-server")}

    response = get(app, "/api/v1/settings/observer-budget")
    assert response.status_code == 200
    assert response.json() == {
        "max_cpu_percent": 5.0,
        "max_memory_bytes": 150_000_000,
        "max_bandwidth_bytes_s": 20_000_000,
    }


def test_graph_reports_unavailable_when_no_snapshot_was_loaded() -> None:
    response = get(create_app(), "/api/v1/graph")
    assert response.status_code == 503
    assert response.json() == {"detail": "No graph snapshot is available"}


def test_graph_returns_the_core_snapshot_contract() -> None:
    snapshot = Snapshot(
        schema_version=1,
        source_id="fixture",
        ts=datetime(2026, 11, 28, tzinfo=timezone.utc),
        ros_distro="jazzy",
        rmw="rmw_fastrtps_cpp",
        domain_id=0,
        env={},
        nodes=[],
        topics=[],
        services=[],
        actions=[],
        tf=TfSnapshot(frames=[]),
        clock=ClockState(sim_time_nodes=[]),
        host=HostState(),
    )
    response = get(create_app(snapshot=snapshot), "/api/v1/graph")
    assert response.status_code == 200
    assert Snapshot.model_validate(response.json()) == snapshot


def test_openapi_exposes_graph_contract_locally() -> None:
    app = create_app()

    response = get(app, "/openapi.json")
    assert response.status_code == 200
    graph_response = response.json()["paths"]["/api/v1/graph"]["get"]["responses"][
        "200"
    ]
    assert graph_response["content"]["application/json"]["schema"] == {
        "$ref": "#/components/schemas/Snapshot"
    }
    assert get(app, "/docs").status_code == 404
    assert get(app, "/redoc").status_code == 404
