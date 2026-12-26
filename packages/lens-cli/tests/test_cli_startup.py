import io
import socket
import sys

import pytest
from fastapi.testclient import TestClient
from lens_cli import startup
from lens_cli.main import main


def capture_demo(monkeypatch):
    def run(server):
        with TestClient(server.config.app, base_url="http://127.0.0.1") as client:
            response = client.get("/api/v1/graph").json()
            assert response["source_id"] == "qos_001"
            assert "QOS-001" in [
                f["rule_id"] for f in client.get("/api/v1/findings").json()
            ]
            assert (
                client.get("/api/v1/graph?source=healthy").json()["source_id"]
                == "healthy"
            )
            assert client.get("/api/v1/findings?source=healthy").json() == []
        server.started = True

    monkeypatch.setattr("uvicorn.Server.run", run)


@pytest.mark.parametrize("command", ["demo", "up"])
def test_demo_and_no_ros_fallback(monkeypatch, tmp_path, command, capsys):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(startup, "observer", lambda: None)
    capture_demo(monkeypatch)
    (tmp_path / "index.html").touch()
    assert main([command, "--ui-directory", str(tmp_path), "--no-open"]) == 0
    assert "/?demo=1" in capsys.readouterr().out
    assert not (tmp_path / ".lens").exists()


def test_setup_unavailable(monkeypatch, capsys):
    monkeypatch.delenv("ROS_DISTRO", raising=False)
    monkeypatch.setattr(startup, "imports", lambda *_: False)
    with socket.socket() as busy:
        busy.bind(("127.0.0.1", 0))
        busy.listen()
        assert main(["setup", "--port", str(busy.getsockname()[1])]) == 1
    output = capsys.readouterr().out
    for item in ("ROS_DISTRO", "rclpy", "roslens demo --port", "Dashboard", "OS"):
        assert item in output


@pytest.mark.skipif(sys.platform != "linux", reason="Linux TCP TIME_WAIT binding")
def test_startup_accepts_a_recently_stopped_http_port() -> None:
    with socket.socket() as listener:
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        address = listener.getsockname()
        assert not startup.available(address[1])
        with socket.create_connection(address, timeout=2) as client:
            connection, _ = listener.accept()
            with connection:
                connection.settimeout(2)
                connection.shutdown(socket.SHUT_WR)
                assert client.recv(1) == b""
                client.shutdown(socket.SHUT_WR)
                assert connection.recv(1) == b""

    with socket.socket() as probe, pytest.raises(OSError):
        probe.bind(address)
    assert startup.available(address[1])


def test_interpreter_selection(monkeypatch):
    monkeypatch.setattr(startup, "interpreters", lambda: ["other", "matching"])
    monkeypatch.setattr(startup, "imports", lambda cmd, _: cmd[0] == "matching")
    assert startup.observer()[0] == "matching"


def test_update_explicit_only(monkeypatch, capsys):
    calls = []

    def request(url, timeout):
        calls.append(url)
        return io.BytesIO(b'{"info":{"version":"0.1.0"}}')

    monkeypatch.setattr(startup, "urlopen", request)
    with pytest.raises(SystemExit):
        main(["update"])
    assert not calls
    assert main(["update", "--check"]) == 0
    assert calls == ["https://pypi.org/pypi/roslens/json"]
    assert "0.1.0" in capsys.readouterr().out


def test_empty_graph_uses_isolated_demo(monkeypatch, tmp_path, capsys):
    import json
    import sys
    from pathlib import Path

    from lens_server.store import SnapshotStore

    graph = json.loads(
        (
            Path(__file__).resolve().parents[3]
            / "fixtures/snapshots/jazzy-fastrtps-healthy.json"
        ).read_text()
    )
    graph["nodes"] = []
    monkeypatch.setattr(
        startup,
        "observer",
        lambda: [sys.executable, "-c", f"print({json.dumps(graph)!r})"],
    )
    capture_demo(monkeypatch)
    (tmp_path / "index.html").touch()
    db = tmp_path / "observations.db"
    assert main(["up", "--database", str(db), "--ui-directory", str(tmp_path)]) == 0
    assert "No nodes discovered" in capsys.readouterr().out
    store = SnapshotStore(db)
    assert store.sources() == []
    store.close()
