"""Exercise the opt-in snapshot builder and its offline trust boundary."""

import json
from hashlib import sha256
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from lens_core.models import Snapshot
from lens_core.rules import evaluate_snapshot
from lens_server import documentation as docs
from lens_server.app import create_app
from lens_server.copilot import Copilot, CopilotRequest

QOS = b"""Quality of Service
==================

.. include:: /etc/passwd

* Reliability

  * Reliable delivery can retry samples.
  * Best effort delivery can lose samples.

.. code-block:: bash

   echo DO_NOT_RENDER

* Durability

  * Transient local publishers retain samples for late subscribers.
"""
FIXTURE = (
    Path(__file__).resolve().parents[3]
    / "fixtures/snapshots/jazzy-fastrtps-qos_001.json"
)


@pytest.fixture
def local_docs(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path))
    path = "source/Concepts/Intermediate/About-Quality-of-Service-Settings.rst"
    source = {"revision": "1" * 40, "files": {path: sha256(QOS).hexdigest()}}
    monkeypatch.setattr(docs, "SOURCES", {"jazzy": source})
    calls = []

    def fetch(url):
        calls.append(url)
        return QOS

    monkeypatch.setattr(docs, "_fetch", fetch)
    raw = docs.build("jazzy")
    source["index_sha256"] = sha256(raw).hexdigest()
    docs.refresh("jazzy")
    assert len(calls) == 2 and calls[0].endswith("/" + source["revision"] + "/" + path)
    monkeypatch.setattr(
        docs, "_fetch", lambda _: pytest.fail("query attempted network")
    )
    return docs.index_path("jazzy")


def test_snapshot_is_local_cited_and_distro_scoped(local_docs):
    hit = docs.search("reliable delivery", "jazzy")[0]
    assert "Reliable delivery" in hit.excerpt
    assert "DO_NOT_RENDER" not in hit.excerpt and "passwd" not in hit.excerpt
    assert (
        hit.url
        == "https://docs.ros.org/en/jazzy/Concepts/Intermediate/About-Quality-of-Service-Settings.html"
    )
    assert "CC BY 4.0" in hit.attribution
    assert not docs.search("delivery", "humble")
    assert not docs.search("delivery", "../../jazzy")
    assert not docs.search("delivery", None)
    assert not docs.search("xylophone", "jazzy")
    assert not docs.search("the and is", "jazzy")
    assert local_docs.stat().st_mode & 0o077 == 0
    local_docs.write_text('{"url":"https://untrusted.invalid"}')
    assert not docs.search("delivery", "jazzy")
    local_docs.unlink()
    assert not docs.search("delivery", "jazzy")


def test_failed_refresh_preserves_previous_index(local_docs, monkeypatch):
    original = local_docs.read_bytes()
    monkeypatch.setattr(docs, "_fetch", lambda _: b"mismatch")
    with pytest.raises(ValueError, match="digest"):
        docs.refresh("jazzy")
    assert local_docs.read_bytes() == original
    monkeypatch.setattr(docs, "build", lambda _: b"[]")
    with pytest.raises(ValueError, match="index"):
        docs.refresh("jazzy")
    assert local_docs.read_bytes() == original


def test_search_and_copilot_cite_reference_without_inventing_findings(local_docs):
    snapshot = Snapshot.model_validate_json(FIXTURE.read_bytes())
    with TestClient(create_app(snapshot)) as client:
        result = (
            client.post(
                "/api/v1/kb/search", json={"query": "QOS-001", "distro": "jazzy"}
            )
            .raise_for_status()
            .json()
        )
        assert result["items"][0]["id"] == "qos-reliability-incompatible"
        reference = result["items"][1]["document"]
        assert reference["url"] in result["items"][1]["links"]
        assert len(json.dumps(result, indent=2)) <= 8192
        unknown = client.post(
            "/api/v1/kb/search", json={"query": "QOS-999 delivery", "distro": "jazzy"}
        ).json()
        assert not unknown["items"]
    request = CopilotRequest(
        question="Why are messages missing?",
        finding_id=evaluate_snapshot(snapshot)[0].id,
    )
    result = Copilot().answer(request, snapshot, evaluate_snapshot(snapshot))
    assert result.references[0].url == reference["url"]
    assert result.sections[0].rule_id == "QOS-001"
    empty = Copilot().answer(request, snapshot, [])
    assert empty.unknowns and not empty.references


def test_pins_cover_supported_distributions():
    assert set(docs.SOURCES) == {"jazzy", "humble", "kilted", "lyrical"}
    for source in docs.SOURCES.values():
        assert len(source["revision"]) == 40
        assert len(source["files"]) == 9
        assert len(source["index_sha256"]) == 64
