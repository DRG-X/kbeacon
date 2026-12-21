from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from lens_server.app import create_app
from lens_server.workspace import WorkspaceService
from lens_workspace.scaffold_verify import ScaffoldVerification

PATH = "/api/v1/workspace/scaffold/verify"
PROMPT = {"prompt": "Create a Python node named test_verify."}
ORIGIN = "http://127.0.0.1"
ORIGIN_HEADERS = {"Origin": ORIGIN}
PREVIEW = PATH.replace("verify", "preview")
APPLY = PATH.replace("verify", "apply")
UNDO = PATH.replace("verify", "undo")


def test_scaffold_verification_requires_explicit_same_origin_enablement(tmp_path: Path):
    app = create_app(workspace=WorkspaceService(tmp_path))
    with TestClient(app) as client:
        assert (
            client.post(
                PATH, json=PROMPT, headers={"Origin": "http://testserver"}
            ).status_code
            == 403
        )
    with TestClient(app, base_url="http://127.0.0.1") as client:
        assert client.post(PATH, json=PROMPT).status_code == 403
        assert (
            client.post(
                PATH, json=PROMPT, headers={"Origin": "https://example.org"}
            ).status_code
            == 403
        )
        assert (
            client.post(
                PATH, json=PROMPT, headers={"Origin": "http://127.0.0.1"}
            ).status_code
            == 404
        )


def test_enabled_verification_preserves_review_digest_when_checks_fail(
    tmp_path, monkeypatch
):
    def fail(spec, distro):
        return ScaffoldVerification(
            distro,
            "sha256:example",
            spec.package_name,
            ("lint",),
            False,
            "failed build",
        )

    monkeypatch.setattr("lens_workspace.scaffold_verify.verify_scaffold", fail)
    workspace = WorkspaceService(
        tmp_path, generation_distro="jazzy", enable_writes=True
    )
    headers = {"Origin": "http://127.0.0.1"}
    with TestClient(
        create_app(workspace=workspace), base_url=ORIGIN, client=("127.0.0.1", 54321)
    ) as client:
        preview = client.post(
            PATH.replace("verify", "preview"), json=PROMPT, headers=headers
        )
        verified = client.post(PATH, json=PROMPT, headers=headers)
    assert preview.status_code == verified.status_code == 200
    result = verified.json()
    assert result["digest"] == preview.json()["digest"]
    assert result["verification"]["passed"] is False
    assert result["verification"]["stages"] == ["lint"]
    assert result["apply_token"] is None and preview.json()["apply_token"] is None
    assert not list(tmp_path.iterdir())


def test_preview_reports_observed_conventions_for_existing_source(tmp_path: Path):
    (tmp_path / "package.xml").write_text(
        '<package format="3"><name>sensor</name><version>0.0.1</version>'
        '<description>Fixture</description><maintainer email="fixture@example.invalid">'
        "Fixture</maintainer><license>UNLICENSED</license>"
        "<export><build_type>ament_python</build_type></export></package>",
        encoding="utf-8",
    )
    for name in ("sample_rate.py", "sensor_status.py"):
        (tmp_path / name).write_text(
            "# SPDX-License-Identifier: MIT\nvalue = 1\n", encoding="utf-8"
        )
    headers = {"Origin": "http://127.0.0.1"}
    with TestClient(
        create_app(workspace=WorkspaceService(tmp_path)), base_url="http://127.0.0.1"
    ) as client:
        preview = client.post(
            PATH.replace("verify", "preview"), json=PROMPT, headers=headers
        )
    assert preview.status_code == 200
    result = preview.json()
    assert result["conventions"]["build_type"] == "ament_python"
    assert result["conventions"]["python_naming"] == "snake_case"
    assert result["conventions"]["license_identifier"] == "MIT"
    assert "SPDX-License-Identifier" not in result["diff"]
    assert not (tmp_path / "src").exists()


@pytest.mark.parametrize("template", ["node_py", "node_cpp"])
def test_provider_repairs_a_rejected_shape_and_only_renders_known_options(
    tmp_path, template
):
    from lens_workspace.scaffold_provider import ScaffoldProviderRequest

    prompt = 'Publish the status text ready "now" on a local heartbeat node.'
    calls = []

    class Provider:
        maximum_turn_cost_microusd = 0

        def complete(self, request):
            calls.append(request)
            proposal = {
                "template": template,
                "package_name": "provider_probe",
                "namespace": "/lab",
                "period_ms": 250,
                "heartbeat_text": 'ready "now"',
            }
            if request.correction is None:
                return {**proposal, "files": {"../../unexpected.py": "invalid"}}
            return proposal

    service = WorkspaceService(
        tmp_path, generation_provider=Provider(), enable_writes=True
    )
    app = create_app(workspace=service)
    request = {"prompt": prompt, "use_provider": True}
    with TestClient(app, base_url=ORIGIN, client=("192.0.2.1", 54321)) as client:
        assert client.get("/api/v1/workspace").json()["generation_provider"] is False
        assert (
            client.post(PREVIEW, json=request, headers=ORIGIN_HEADERS).status_code
            == 403
        )
        assert not calls
    with TestClient(app, base_url=ORIGIN, client=("127.0.0.1", 54321)) as client:
        assert client.get("/api/v1/workspace").json()["generation_provider"] is True
        assert (
            client.post(
                PREVIEW, json={"prompt": prompt}, headers=ORIGIN_HEADERS
            ).status_code
            == 422
        )
        assert not calls
        response = client.post(PREVIEW, json=request, headers=ORIGIN_HEADERS)
        assert response.status_code == 200
        result = response.json()
        assert not (tmp_path / "src").exists()
        assert calls == [
            ScaffoldProviderRequest(prompt),
            ScaffoldProviderRequest(prompt, "invalid_proposal"),
        ]
        assert (
            "/lab/provider_probe" in result["diff"]
            and "period_ms: 250" in result["diff"]
        )
        approval = {key: result[key] for key in ("digest", "apply_token")}
        receipt = client.post(APPLY, json=approval, headers=ORIGIN_HEADERS)
        assert receipt.status_code == 200 and len(calls) == 2
        target = tmp_path / "src/provider_probe"
        if template == "node_py":
            body = (target / "provider_probe/provider_probe.py").read_text()
            assert """String(data='ready "now"')""" in body
        else:
            body = (target / "src/provider_probe.cpp").read_text()
            assert r'message.data = "ready \"now\"";' in body
        assert not client.get("/api/v1/workspace/codegraph").json()["issues"]
        assert (
            client.post(UNDO, json=receipt.json(), headers=ORIGIN_HEADERS).status_code
            == 204
        )
        assert not target.exists()


def test_provider_retries_a_real_static_check_before_preview(tmp_path, monkeypatch):
    from lens_workspace import scaffold_provider
    from lens_workspace.authoring_scaffold import render_scaffold

    seen = []

    class Provider:
        maximum_turn_cost_microusd = 0

        def complete(self, request):
            seen.append(request.correction)
            return {"template": "node_py", "package_name": "test_verify"}

    def render_first_draft_with_missing_dependency(spec):
        files = render_scaffold(spec)
        if seen == [None]:
            path = "src/test_verify/test_verify/test_verify.py"
            files[path] += b"\nfrom geometry_msgs.msg import Pose\n"
        return files

    monkeypatch.setattr(
        scaffold_provider, "render_scaffold", render_first_draft_with_missing_dependency
    )
    workspace = WorkspaceService(
        tmp_path, generation_provider=Provider(), enable_writes=True
    )
    with TestClient(
        create_app(workspace=workspace), base_url=ORIGIN, client=("127.0.0.1", 54321)
    ) as client:
        response = client.post(
            PREVIEW, json={**PROMPT, "use_provider": True}, headers=ORIGIN_HEADERS
        )
    assert response.status_code == 200 and response.json()["apply_token"]
    assert seen == [None, "failed_static_checks"]
    assert "geometry_msgs" not in response.json()["diff"]
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("recovers", [True, False])
def test_provider_verification_retries_and_keeps_logs_local(
    tmp_path, monkeypatch, recovers
):
    from lens_workspace.scaffold_provider import ScaffoldProviderRequest

    replies = []
    builds = []

    class Provider:
        maximum_turn_cost_microusd = 0

        def complete(self, request):
            replies.append(request)
            return {
                "template": "node_py",
                "package_name": "test_verify",
                "heartbeat_text": "recovered"
                if recovers and len(replies) > 1
                else "first draft",
            }

    def verify(spec, distro):
        builds.append(spec.heartbeat_text)
        passed = spec.heartbeat_text == "recovered"
        return ScaffoldVerification(
            distro,
            "sha256:fixture",
            spec.package_name,
            ("lint", "build", "test", "smoke", "doctor") if passed else ("lint",),
            passed,
            "Fixture sandbox output" if passed else "private-path /fixture/failure",
        )

    monkeypatch.setattr("lens_workspace.scaffold_verify.verify_scaffold", verify)
    workspace = WorkspaceService(
        tmp_path,
        generation_distro="jazzy",
        generation_provider=Provider(),
        enable_writes=True,
    )
    with TestClient(
        create_app(workspace=workspace), base_url=ORIGIN, client=("127.0.0.1", 54321)
    ) as client:
        response = client.post(
            PATH, json={**PROMPT, "use_provider": True}, headers=ORIGIN_HEADERS
        )
        assert response.status_code == 200
        result = response.json()
        assert result["verification"]["passed"] is recovers
        assert bool(result["apply_token"]) is recovers
        assert not list(tmp_path.iterdir())
        assert replies == [ScaffoldProviderRequest(PROMPT["prompt"])] + [
            ScaffoldProviderRequest(PROMPT["prompt"], "failed_verification", ("lint",))
        ] * (1 if recovers else 2)
        assert builds == (
            ["first draft", "recovered"] if recovers else ["first draft"] * 3
        )
        if recovers:
            assert "first draft" not in result["diff"]
            approval = {key: result[key] for key in ("digest", "apply_token")}
            response = client.post(APPLY, json=approval, headers=ORIGIN_HEADERS)
            assert response.status_code == 200
            source = tmp_path / "src/test_verify/test_verify/test_verify.py"
            assert "String(data='recovered')" in source.read_text()
        else:
            assert "private-path /fixture/failure" in result["verification"]["log"]


def test_paid_scaffold_adapter_is_rejected_before_calling(tmp_path):
    class PaidProvider:
        maximum_turn_cost_microusd = 1

        def complete(self, request):
            pytest.fail("An adapter declaring a cost was called")

    workspace = WorkspaceService(tmp_path, generation_provider=PaidProvider())
    with TestClient(
        create_app(workspace=workspace), base_url=ORIGIN, client=("127.0.0.1", 54321)
    ) as client:
        assert client.get("/api/v1/workspace").json()["generation_provider"] is False
        result = client.post(
            PREVIEW, json={**PROMPT, "use_provider": True}, headers=ORIGIN_HEADERS
        )
        assert result.status_code == 422
        assert "zero-cost" in result.json()["detail"]
    assert not list(tmp_path.iterdir())


def test_scaffold_applies_only_exact_review_once_and_undoes_exact_bytes(tmp_path):
    workspace = WorkspaceService(tmp_path, enable_writes=True)
    ui = tmp_path.parent / "dashboard"
    ui.mkdir()
    (ui / "index.html").write_text("<!doctype html><title>Fixture</title>")
    with TestClient(
        create_app(workspace=workspace, ui_directory=ui),
        base_url=ORIGIN,
        client=("127.0.0.1", 54321),
    ) as client:
        assert client.get("/").headers["X-Frame-Options"] == "DENY"
        preview = client.post(PREVIEW, json=PROMPT, headers=ORIGIN_HEADERS)
        assert (
            preview.status_code == 200
            and preview.headers["Cache-Control"] == "no-store"
        )
        review = preview.json()
        approval = {key: review[key] for key in ("digest", "apply_token")}
        assert not list(tmp_path.iterdir())
        assert client.post(APPLY, json=approval).status_code == 403
        assert (
            client.post(
                APPLY, json=approval, headers={"Origin": "https://example.org"}
            ).status_code
            == 403
        )
        assert (
            client.post(
                "http://localhost" + APPLY,
                json=approval,
                headers={"Origin": "http://localhost"},
            ).status_code
            == 409
        )
        assert (
            client.post(
                APPLY, json={**approval, "digest": "0" * 64}, headers=ORIGIN_HEADERS
            ).status_code
            == 409
        )
        applied = client.post(APPLY, json=approval, headers=ORIGIN_HEADERS)
        assert (
            applied.status_code == 200
            and applied.headers["Cache-Control"] == "no-store"
        )
        assert (
            client.post(APPLY, json=approval, headers=ORIGIN_HEADERS).status_code == 409
        )
        manifest = tmp_path / "src/test_verify/package.xml"
        original = manifest.read_bytes()
        assert b"<name>test_verify</name>" in original
        assert any(
            row["name"] == "test_verify"
            for row in client.get("/api/v1/workspace").json()["packages"]
        )
        receipt = applied.json()
        assert client.post(UNDO, json=receipt).status_code == 403
        assert (
            client.post(
                "http://localhost" + UNDO,
                json=receipt,
                headers={"Origin": "http://localhost"},
            ).status_code
            == 403
        )
        assert (
            client.post(
                UNDO, json={**receipt, "proof": "0" * 64}, headers=ORIGIN_HEADERS
            ).status_code
            == 403
        )
        manifest.write_bytes(original + b"\n<!-- changed -->\n")
        assert (
            client.post(UNDO, json=receipt, headers=ORIGIN_HEADERS).status_code == 409
        )
        assert manifest.read_bytes().endswith(b"<!-- changed -->\n")
        manifest.write_bytes(original)
        assert (
            client.post(UNDO, json=receipt, headers=ORIGIN_HEADERS).status_code == 204
        )
        assert not (tmp_path / "src").exists()
        assert (
            client.post(UNDO, json=receipt, headers=ORIGIN_HEADERS).status_code == 409
        )


def test_verified_package_review_checks_unchanged_rendered_files(tmp_path, monkeypatch):
    from lens_workspace.authoring_scaffold import render_scaffold
    from lens_workspace.scaffold_intent import parse_scaffold_intent

    spec = parse_scaffold_intent(PROMPT["prompt"])
    manifest = "src/test_verify/package.xml"
    original = render_scaffold(spec)[manifest]
    path = tmp_path / manifest
    path.parent.mkdir(parents=True)
    path.write_bytes(original)

    def succeed(spec, distro):
        return ScaffoldVerification(
            distro,
            "sha256:example",
            spec.package_name,
            ("lint", "build", "test", "smoke", "doctor"),
            True,
            "Fixture result",
        )

    monkeypatch.setattr("lens_workspace.scaffold_verify.verify_scaffold", succeed)
    workspace = WorkspaceService(
        tmp_path, generation_distro="jazzy", enable_writes=True
    )
    with TestClient(
        create_app(workspace=workspace), base_url=ORIGIN, client=("127.0.0.1", 54321)
    ) as client:
        standalone = client.post(
            PREVIEW,
            json={"template": "params_yaml", "name": spec.package_name},
            headers=ORIGIN_HEADERS,
        )
        assert standalone.status_code == 200 and standalone.json()["apply_token"]
        verified = client.post(PATH, json=PROMPT, headers=ORIGIN_HEADERS)
        result = verified.json()
        assert result["verification"]["passed"] is True
        assert manifest not in result["files"]
        approval = {key: result[key] for key in ("digest", "apply_token")}
        path.write_bytes(original + b"\n<!-- changed during review -->\n")
        assert (
            client.post(APPLY, json=approval, headers=ORIGIN_HEADERS).status_code == 409
        )
        assert not (path.parent / "setup.py").exists()


def test_scaffold_token_requires_local_opt_in_and_a_fresh_review(tmp_path, monkeypatch):
    local = {"base_url": ORIGIN, "client": ("127.0.0.1", 54321)}
    with TestClient(
        create_app(workspace=WorkspaceService(tmp_path)), **local
    ) as client:
        preview = client.post(PREVIEW, json=PROMPT, headers=ORIGIN_HEADERS)
        assert preview.json()["apply_token"] is None
        invalid = {"digest": "0" * 64, "apply_token": "0" * 32}
        assert (
            client.post(APPLY, json=invalid, headers=ORIGIN_HEADERS).status_code == 404
        )
    app = create_app(workspace=WorkspaceService(tmp_path, enable_writes=True))
    with TestClient(app, base_url=ORIGIN, client=("192.0.2.1", 54321)) as client:
        preview = client.post(PREVIEW, json=PROMPT, headers=ORIGIN_HEADERS)
        assert preview.json()["apply_token"] is None
        assert (
            client.post(APPLY, json=invalid, headers=ORIGIN_HEADERS).status_code == 403
        )
    with TestClient(app, **local) as client:
        review = client.post(PREVIEW, json=PROMPT, headers=ORIGIN_HEADERS).json()
        approval = {key: review[key] for key in ("digest", "apply_token")}
        manifest = tmp_path / "src/test_verify/package.xml"
        manifest.parent.mkdir(parents=True)
        manifest.write_bytes(b"Local file created after review.\n")
        assert (
            client.post(APPLY, json=approval, headers=ORIGIN_HEADERS).status_code == 409
        )
        assert manifest.read_bytes() == b"Local file created after review.\n"
        with monkeypatch.context() as clock:
            clock.setattr("lens_server.workspace.monotonic", lambda: 0)
            review = client.post(PREVIEW, json=PROMPT, headers=ORIGIN_HEADERS).json()
            approval = {key: review[key] for key in ("digest", "apply_token")}
            clock.setattr("lens_server.workspace.monotonic", lambda: 601)
            assert (
                client.post(APPLY, json=approval, headers=ORIGIN_HEADERS).status_code
                == 409
            )
        assert manifest.read_bytes() == b"Local file created after review.\n"
