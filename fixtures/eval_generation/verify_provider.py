"""Exercise a bounded, zero-cost correction through the real Jazzy verifier."""

from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from fastapi.testclient import TestClient
from lens_server.app import create_app
from lens_server.workspace import WorkspaceService
from lens_workspace import scaffold_verify
from lens_workspace.authoring_scaffold import ScaffoldSpec, render_scaffold
from lens_workspace.scaffold_provider import ScaffoldProviderRequest
from lens_workspace.scaffold_verify import ScaffoldDistro, ScaffoldVerification

ORIGIN = "http://127.0.0.1"
API = "/api/v1/workspace/scaffold"
PROMPT = "Generate a Python heartbeat node named provider_probe under /lab with ticks that wrap after three."
LONG_TEXT = "System heartbeat monitor reports nominal operation for this unit"
SHORT_TEXT = "System ready"
STAGES = ("lint", "build", "test", "smoke", "doctor")


class LocalProvider:
    maximum_turn_cost_microusd = 0

    def __init__(self) -> None:
        self.requests: list[ScaffoldProviderRequest] = []

    def complete(self, request: ScaffoldProviderRequest) -> dict[str, str | int | None]:
        self.requests.append(request)
        return {
            "template": "node_py",
            "package_name": "provider_probe",
            "namespace": "/lab",
            "heartbeat_text": LONG_TEXT if request.correction is None else SHORT_TEXT,
            "heartbeat_cycle_length": 3 if request.correction else None,
        }


def main() -> None:
    provider = LocalProvider()
    attempts: list[tuple[ScaffoldSpec, ScaffoldVerification]] = []
    verify = scaffold_verify.verify_scaffold

    def record_verification(
        spec: ScaffoldSpec, distro: ScaffoldDistro
    ) -> ScaffoldVerification:
        result = verify(spec, distro)
        attempts.append((spec, result))
        if len(attempts) == 1:
            assert not result.passed and result.stages == (), result.log
            assert "E501 line too long" in result.log, result.log
        else:
            assert result.passed and result.stages == STAGES, result.log
            assert "Observed /lab/provider_probe for 10 seconds" in result.log
        return result

    with TemporaryDirectory(prefix="roslens-provider-fixture-") as directory:
        root = Path(directory)
        workspace = WorkspaceService(
            root,
            generation_distro="jazzy",
            generation_provider=provider,
            enable_writes=True,
        )
        with (
            patch.object(scaffold_verify, "verify_scaffold", record_verification),
            TestClient(
                create_app(workspace=workspace),
                base_url=ORIGIN,
                client=("127.0.0.1", 54321),
                headers={"Origin": ORIGIN},
            ) as client,
        ):
            review = client.post(
                f"{API}/verify", json={"prompt": PROMPT, "use_provider": True}
            )
            assert review.status_code == 200, review.text
            assert not list(root.iterdir())
            approval = review.json()
            assert approval["verification"]["passed"]
            assert tuple(approval["verification"]["stages"]) == STAGES
            assert SHORT_TEXT in approval["diff"] and LONG_TEXT not in approval["diff"]
            assert provider.requests == [
                ScaffoldProviderRequest(PROMPT),
                ScaffoldProviderRequest(PROMPT, "failed_verification", (), "E501"),
            ]
            assert len(attempts) == 2
            (first_spec, first_check), (final_spec, final_check) = attempts
            assert first_spec.heartbeat_text == LONG_TEXT
            assert final_spec.heartbeat_text == SHORT_TEXT
            assert final_spec.heartbeat_cycle_length == 3
            assert first_check.image == final_check.image

            receipt = client.post(
                f"{API}/apply",
                json={name: approval[name] for name in ("digest", "apply_token")},
            )
            assert receipt.status_code == 200, receipt.text
            files = render_scaffold(final_spec)
            assert (
                b"self._heartbeat_tick % 3 + 1"
                in files["src/provider_probe/provider_probe/provider_probe.py"]
            )
            assert set(files) == set(approval["files"])
            assert all(
                (root / path).read_bytes() == data for path, data in files.items()
            )
            undone = client.post(f"{API}/undo", json=receipt.json())
            assert undone.status_code == 204, undone.text
            assert all(not (root / path).exists() for path in files)

    lint_error = next(
        line.strip() for line in first_check.log.splitlines() if "E501" in line
    )
    print(f"Jazzy [{final_check.image}] rejected the first draft: {lint_error}")
    print("The second attempt passed lint, build, test, smoke and Doctor.")
    print(f"Approved the exact corrected patch and undid {len(files)} generated files.")


if __name__ == "__main__":
    main()
