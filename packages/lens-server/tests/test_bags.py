import asyncio
import runpy
from pathlib import Path

from httpx import ASGITransport, AsyncClient
from lens_server.app import create_app
from lens_server.bags import BagService

GENERATOR = Path(__file__).resolve().parents[3] / "fixtures" / "bags" / "generate.py"


def test_recorded_log_error_markers_are_local_and_precise(tmp_path: Path) -> None:
    recordings = tmp_path / "recordings"
    recordings.mkdir()
    runpy.run_path(str(GENERATOR))["generate_rosout_recording"](recordings)
    service = BagService(recordings, tmp_path / "cache")
    app = create_app(bags=service)

    async def verify() -> None:
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            headers = {"Origin": "http://testserver"}
            accepted = await client.post(
                "/api/v1/bags", json={"path": "rosout.mcap"}, headers=headers
            )
            assert accepted.status_code == 202, accepted.text
            for _ in range(250):
                job = (await client.get(f"/api/v1/jobs/{accepted.json()['id']}")).json()
                if job["state"] in {"failed", "complete"}:
                    break
                await asyncio.sleep(0.02)
            assert job["state"] == "complete", job

            url = f"/api/v1/bags/{job['bag_id']}/log-errors"
            selection = {
                "start_ns": "1700000001000000037",
                "end_ns": "1700000001000000038",
                "limit": 1,
            }
            assert (await client.post(url, json=selection)).status_code == 403
            cross_origin = await client.post(
                url, json=selection, headers={"Origin": "https://external.example"}
            )
            assert cross_origin.status_code == 403
            response = await client.post(url, json=selection, headers=headers)
            assert response.status_code == 200, response.text
            assert response.headers["cache-control"] == "no-store"
            assert response.json() == {
                "markers": [
                    {
                        "timestamp_ns": selection["start_ns"],
                        "level": "error",
                        "logger": "drive.controller",
                        "message": "Lost motor feedback <drive>",
                    }
                ],
                "truncated": True,
            }
            for invalid in (
                {"start_ns": "-1"},
                {"start_ns": "9000000000000000000", "end_ns": "9223372036854775808"},
                {"start_ns": "5", "end_ns": "5"},
                {"limit": 101},
            ):
                assert (
                    await client.post(url, json=invalid, headers=headers)
                ).status_code == 422

    try:
        asyncio.run(verify())
    finally:
        service.close()


def test_index_and_report_through_same_origin_api(tmp_path: Path) -> None:
    recordings = tmp_path / "recordings"
    runpy.run_path(str(GENERATOR))["generate"](recordings)
    (recordings / "outside.mcap").symlink_to(GENERATOR)
    (recordings / "truncated.mcap").write_bytes(
        (recordings / "sample.mcap").read_bytes()[:-5]
    )
    bags = BagService(recordings, tmp_path / "cache")
    app = create_app(bags=bags)

    async def verify() -> None:
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            request = {"path": "sample.mcap"}
            unsafe = await client.post(
                "/api/v1/bags",
                json=request,
                headers={"Origin": "https://external.example"},
            )
            assert unsafe.status_code == 403
            headers = {"Origin": "http://testserver"}
            for path in ("../sample.mcap", "outside.mcap"):
                assert (
                    await client.post(
                        "/api/v1/bags", json={"path": path}, headers=headers
                    )
                ).status_code == 400
            accepted = await client.post("/api/v1/bags", json=request, headers=headers)
            assert accepted.status_code == 202
            job = accepted.json()
            for _ in range(250):
                current = (await client.get(f"/api/v1/jobs/{job['id']}")).json()
                if current["state"] in {"failed", "complete"}:
                    break
                await asyncio.sleep(0.02)
            assert current["state"] == "complete", current
            prefix = f"/api/v1/bags/{current['bag_id']}"
            summary = (await client.get(prefix + "/summary")).json()
            assert summary["storage"] == "mcap"
            assert summary["start_ns"] == "1700000000000000000"
            rows = (
                await client.get(
                    prefix + "/series", params={"field": "/reading:reading"}
                )
            ).json()
            assert [row["value"] for row in rows] == [1, 4, -2, 3]
            metric = await client.get(
                prefix + "/query",
                params={
                    "topic": "/reading",
                    "aggregation": "first",
                    "start_ns": "1700000000000000001",
                    "end_ns": "1700000001000000000",
                },
            )
            assert metric.status_code == 200, metric.text
            assert metric.json()["value"] == "1700000000500000000"
            assert metric.json()["query"]["start_ns"] == "1700000000000000001"
            report = await client.post(prefix + "/report")
            assert report.status_code == 200
            assert "default-src 'none'" in report.headers["content-security-policy"]
            assert "https://" not in report.text
            selection = {
                "field": "/reading:reading",
                "start_ns": "1700000000000000001",
                "end_ns": "1700000001000000000",
            }
            blocked_slice = await client.post(
                prefix + "/slice",
                json=selection,
                headers={"Origin": "https://external.example"},
            )
            assert blocked_slice.status_code == 403
            csv = await client.post(prefix + "/slice", json=selection, headers=headers)
            assert csv.status_code == 200, csv.text
            assert csv.headers["content-type"].startswith("text/csv")
            assert csv.headers["cache-control"] == "no-store"
            assert (
                'filename="roslens-bag-slice.csv"' in csv.headers["content-disposition"]
            )
            assert csv.text.splitlines() == [
                "timestamp_ns,topic,/reading:reading",
                "1700000000500000000,/reading,4.0",
            ]
            parquet = await client.post(
                prefix + "/slice",
                json=selection | {"format": "parquet"},
                headers=headers,
            )
            assert parquet.status_code == 200, parquet.text
            assert parquet.content.startswith(b"PAR1") and parquet.content.endswith(
                b"PAR1"
            )
            assert parquet.headers["content-type"] == "application/vnd.apache.parquet"
            blocked_pdf = await client.post(
                prefix + "/report",
                params={"format": "pdf"},
                headers={"Origin": "https://external.example"},
            )
            assert blocked_pdf.status_code == 403

            reference = await client.post(
                "/api/v1/bags", json={"path": "signals_healthy.mcap"}, headers=headers
            )
            assert reference.status_code == 202
            reference_job = reference.json()
            for _ in range(250):
                previous = (
                    await client.get(f"/api/v1/jobs/{reference_job['id']}")
                ).json()
                if previous["state"] in {"failed", "complete"}:
                    break
                await asyncio.sleep(0.02)
            assert previous["state"] == "complete", previous

            comparison = {
                "baseline_bag_id": current["bag_id"],
                "candidate_bag_id": previous["bag_id"],
                "baseline_anchor_ns": "1700000000000000001",
                "candidate_anchor_ns": "1700000000000000002",
                "fields": ["/reading:reading"],
            }
            assert (
                await client.post(
                    "/api/v1/bags/compare",
                    json=comparison,
                    headers={"Origin": "https://external.example"},
                )
            ).status_code == 403
            compared = await client.post(
                "/api/v1/bags/compare", json=comparison, headers=headers
            )
            assert compared.status_code == 200, compared.text
            result = compared.json()
            assert result["alignment"]["mode"] == "event"
            assert result["alignment"]["baseline_anchor_ns"] == "1700000000000000001"
            assert result["alignment"]["candidate_anchor_ns"] == "1700000000000000002"
            assert result["alignment"]["start_ns"] == "-1"
            reading = next(
                row for row in result["topics"] if row["topic"] == "/reading"
            )
            assert reading["baseline"]["first_offset_ns"] == "-1"
            assert reading["candidate"] is None
            assert result["signals"][0]["baseline"]["count"] > 0
            assert result["signals"][0]["candidate"]["issue"]

            for invalid_id, status_code in (
                ("../signals_healthy.mcap", 422),
                ("f" * 64, 404),
            ):
                invalid = await client.get(
                    prefix + "/findings", params={"reference_bag_id": invalid_id}
                )
                assert invalid.status_code == status_code

            response = await client.get(
                prefix + "/findings",
                params=[
                    ("expected_topic", "/reading"),
                    ("expected_topic", "/also_required"),
                    ("reference_bag_id", previous["bag_id"]),
                    ("use_sim_time", "true"),
                ],
            )
            assert response.status_code == 200, response.text
            evidence = {
                (item["rule_id"], tuple(item["entities"])) for item in response.json()
            }
            assert ("BAG-007", ("/clock",)) in evidence
            assert ("BAG-008", ("/required",)) in evidence
            assert ("BAG-008", ("/also_required",)) in evidence
            assert ("BAG-008", ("/reading",)) not in evidence

            report = await client.post(
                prefix + "/report",
                params={"expected_topic": "/also_required", "use_sim_time": "true"},
            )
            assert report.status_code == 200, report.text
            assert "No messages for the expected topic /also_required" in report.text
            assert "Simulated time was declared" in report.text

            truncated = await client.post(
                "/api/v1/bags", json={"path": "truncated.mcap"}, headers=headers
            )
            assert truncated.status_code == 202
            truncated_job = truncated.json()
            for _ in range(250):
                failed = (
                    await client.get(f"/api/v1/jobs/{truncated_job['id']}")
                ).json()
                if failed["state"] in {"failed", "complete"}:
                    break
                await asyncio.sleep(0.02)
            assert failed["state"] == "failed", failed
            assert failed["bag_id"] is None
            assert failed["problem"] == "BAG-010 · The MCAP file is truncated."

    try:
        asyncio.run(verify())
    finally:
        bags.close()
