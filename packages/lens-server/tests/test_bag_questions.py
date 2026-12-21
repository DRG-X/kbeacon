import runpy
from pathlib import Path
from time import monotonic, sleep

from fastapi.testclient import TestClient
from lens_server.app import create_app
from lens_server.bags import BagService

GENERATOR = Path(__file__).resolve().parents[3] / "fixtures" / "bags" / "generate.py"


def test_bag_question_access_and_exact_wire_timestamps(tmp_path: Path) -> None:
    recordings = tmp_path / "recordings"
    runpy.run_path(str(GENERATOR))["generate"](recordings)
    service = BagService(recordings, tmp_path / "cache")
    with TestClient(create_app(bags=service)) as client:
        headers = {"Origin": "http://testserver"}
        queued = client.post(
            "/api/v1/bags", json={"path": "sample.mcap"}, headers=headers
        )
        assert queued.status_code == 202
        job_url = f"/api/v1/jobs/{queued.json()['id']}"
        deadline = monotonic() + 5
        while True:
            job = client.get(job_url).json()
            if (
                job["state"] not in {"queued", "reading", "finalizing"}
                or monotonic() >= deadline
            ):
                break
            sleep(0.02)
        assert job["state"] == "complete", job
        url = f"/api/v1/bags/{job['bag_id']}/questions"
        question = "When was the first /status message after 5 seconds?"
        assert client.post(url, json={"question": question}).status_code == 403
        assert (
            client.post(
                url,
                json={"question": question},
                headers={"Origin": "https://external.example"},
            ).status_code
            == 403
        )
        for invalid in ("", "   ", "a" * 2001):
            assert (
                client.post(
                    url, json={"question": invalid}, headers=headers
                ).status_code
                == 422
            )
        response = client.post(url, json={"question": question}, headers=headers)
        assert response.status_code == 200, response.text
        answer = response.json()
        assert answer["status"] == "answered"
        assert (
            answer["answer"]
            == "The first recorded /status message was at 6 s from the start."
        )
        [evidence] = answer["evidence"]
        assert (
            evidence["value"]
            == evidence["start_ns"]
            == evidence["end_ns"]
            == "1700000006000000000"
        )
        assert (
            evidence["query"]["start_ns"]
            == evidence["query_start_ns"]
            == "1700000005000000001"
        )
        assert evidence["query_end_ns"] == "1700000006000000001"
