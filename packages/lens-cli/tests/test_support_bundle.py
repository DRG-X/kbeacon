import json
import tarfile
from pathlib import Path

from lens_cli.main import main

FIXTURE = (
    Path(__file__).resolve().parents[3]
    / "fixtures/snapshots/jazzy-fastrtps-qos_001.json"
)


def test_support_bundle_includes_only_allowlisted_aggregates(tmp_path, monkeypatch):
    private = "private-capture-laboratory"
    monkeypatch.setenv("ANTHROPIC_API_KEY", private)
    snapshot = json.loads(FIXTURE.read_bytes())
    snapshot.update(
        source_id=private,
        domain_id=187,
        ros_distro=private,
        rmw=private,
        env={"ROS_STATIC_PEERS": private},
    )
    snapshot["nodes"][0]["parameters"] = [{"name": "hidden", "value": private}]
    snapshot["logs"] = [
        {
            "ts": snapshot["ts"],
            "node": private,
            "level": "error",
            "message": private,
        }
    ]
    source = tmp_path / f"{private}.json"
    source.write_text(json.dumps(snapshot))
    bundle = tmp_path / "archive.tar.gz"
    command = ["support-bundle", "--snapshot", str(source), "--output", str(bundle)]
    assert main(command) == 0
    assert bundle.stat().st_mode & 0o777 == 0o600
    with tarfile.open(bundle) as archive:
        assert archive.getnames() == ["manifest.json", "README.txt"]
        assert all(member.isfile() for member in archive.getmembers())
        contents = archive.extractfile("manifest.json").read()
        assert private.encode() not in contents and b"/fixture_qos" not in contents
        report = json.loads(contents)
        assert report["snapshot"]["distro"] == report["snapshot"]["rmw"] == "other"
        assert "domain_id" not in report["snapshot"]
        assert report["snapshot"]["findings"] == [
            {"rule": "QOS-001", "severity": "error", "count": 1}
        ]
    original = bundle.read_bytes()
    assert main(command) == 4
    assert bundle.read_bytes() == original
    assert not list(tmp_path.glob(".roslens-support-*"))


def test_support_bundle_without_snapshot_skips_graph_data(tmp_path):
    target = tmp_path / "minimal.tar.gz"
    assert main(["support-bundle", "--output", str(target)]) == 0
    with tarfile.open(target) as archive:
        assert "snapshot" not in json.load(archive.extractfile("manifest.json"))
