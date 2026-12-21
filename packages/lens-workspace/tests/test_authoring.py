import os
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from pathlib import Path

import pytest
from lens_workspace import authoring, diagnose_workspace, scan_workspace
from lens_workspace.authoring import (
    PatchConflictError,
    PatchSafetyError,
    apply_preview,
    preview_changes,
    undo_patch,
)
from lens_workspace.authoring_scaffold import (
    ScaffoldLanguage,
    ScaffoldSpec,
    ScaffoldTemplate,
    render_scaffold,
)


@pytest.mark.parametrize(
    ("template", "num_ticks"),
    [("node_py", True), ("node_cpp", 0), ("node_cpp", 1 << 31), ("service_server", 3)],
)
def test_heartbeat_cycle_requires_a_heartbeat_and_bounded_tick_count(
    template: ScaffoldTemplate, num_ticks: int
) -> None:
    with pytest.raises(PatchSafetyError, match="heartbeat cycle length"):
        render_scaffold(
            ScaffoldSpec(template, "cycle_probe", heartbeat_cycle_length=num_ticks)
        )


@pytest.mark.parametrize(
    ("template", "expected"),
    [
        (
            "lifecycle_py",
            "310a3becb6092747dea887f2f9870d069568c85eb05c2e5a777c25f324ef494a",
        ),
        (
            "lifecycle_cpp",
            "658e4634ee7fc09ec8973f164d781db5718f10b50fb70c2925ff6cb187f4a914",
        ),
        (
            "composable_cpp",
            "22b21f149fc40d69c227c5202415889d93fa7e3414ce5bab2202885eaf6c5474",
        ),
    ],
)
def test_managed_scaffold_matches_reviewed_output(
    template: ScaffoldTemplate, expected: str
) -> None:
    files = render_scaffold(
        ScaffoldSpec(
            template, "example_pkg", node_name="example_node", namespace="/demo"
        )
    )
    checksum = sha256()
    for path, content in sorted(files.items()):
        checksum.update(path.encode() + b"\x00" + content + b"\x00")
    assert checksum.hexdigest() == expected


@pytest.mark.parametrize(
    ("template", "language", "package", "expected"),
    [
        (
            "service_server",
            "python",
            "service_example",
            "b28081f8ee547088de20ca0e5a0858de67e705535544965f1e1f42b4ce529422",
        ),
        (
            "service_server",
            "cpp",
            "service_example",
            "ceb33e61553dfc38a668cfa9495c7e85012be484692f9157821f0e1535d156ae",
        ),
        (
            "service_client",
            "python",
            "service_example",
            "8814f48dd772e7166767b89a76e4f351c91e162cc6061697c19a1e199784cace",
        ),
        (
            "service_client",
            "cpp",
            "service_example",
            "054a3e4b77b3b114ee401013d8be1cd0a84b7e81d98ad58dd939defae3e6e424",
        ),
        (
            "action_server",
            "python",
            "action_example",
            "1ed42937931708d3a0b4288c5458d3e5ec649a4e0de1b25cd515bf59782cdf19",
        ),
        (
            "action_server",
            "cpp",
            "action_example",
            "73b63220578fbe0df7b52262810e97680d0c98944a6f5058c30b38ed115d3356",
        ),
        (
            "action_client",
            "python",
            "action_example",
            "dcf421a59d0ec03edb5ab396d1965b77ae5a31a991d47d04c447b38826832625",
        ),
        (
            "action_client",
            "cpp",
            "action_example",
            "b4cf24bd01be87ab4085912aa9704061c6e20fe160d96fca598daeb7d48dbec8",
        ),
    ],
)
def test_client_and_server_scaffolds_match_reviewed_output(
    template: ScaffoldTemplate, language: ScaffoldLanguage, package: str, expected: str
) -> None:
    files = render_scaffold(
        ScaffoldSpec(
            template,
            package,
            node_name="example_node",
            namespace="/demo",
            language=language,
        )
    )
    checksum = sha256()
    for path, content in sorted(files.items()):
        checksum.update(path.encode() + b"\x00" + content + b"\x00")
    assert checksum.hexdigest() == expected


@pytest.mark.parametrize("template", ["service_server", "action_client"])
def test_service_and_action_default_to_python(template: ScaffoldTemplate) -> None:
    assert render_scaffold(ScaffoldSpec(template, "example")) == render_scaffold(
        ScaffoldSpec(template, "example", language="python")
    )
    with pytest.raises(PatchSafetyError, match="only for a service or action scaffold"):
        render_scaffold(ScaffoldSpec("node_py", "example", language="cpp"))


def test_service_client_scaffold_exposes_dependency_and_callback_faults(
    tmp_path: Path,
) -> None:
    files = render_scaffold(ScaffoldSpec("service_client", "example"))
    preview = preview_changes(tmp_path, files)
    apply_preview(preview, expected_digest=preview.digest)
    healthy = diagnose_workspace(scan_workspace(tmp_path))
    assert not healthy.diagnostics and not healthy.issues

    client = tmp_path / "src/example/example/example.py"
    source = client.read_bytes()
    client.write_bytes(source.replace(b".call_async(", b".call("))
    manifest = tmp_path / "src/example/package.xml"
    content = manifest.read_bytes()
    manifest.write_bytes(
        content.replace(b"  <exec_depend>std_srvs</exec_depend>\n", b"")
    )
    faults = diagnose_workspace(scan_workspace(tmp_path))
    assert not faults.issues
    assert {item.code for item in faults.diagnostics} == {"CONC-001", "DEP-001"}


def test_action_scaffold_requires_declared_action_interface(tmp_path: Path) -> None:
    files = render_scaffold(ScaffoldSpec("action_client", "example"))
    preview = preview_changes(tmp_path, files)
    apply_preview(preview, expected_digest=preview.digest)
    healthy = diagnose_workspace(scan_workspace(tmp_path))
    assert not healthy.diagnostics and not healthy.issues

    manifest = tmp_path / "src/example/package.xml"
    manifest.write_bytes(
        manifest.read_bytes().replace(
            b"  <exec_depend>example_interfaces</exec_depend>\n", b""
        )
    )
    fault = diagnose_workspace(scan_workspace(tmp_path))
    assert not fault.issues
    assert [(issue.code, issue.path) for issue in fault.diagnostics] == [
        ("DEP-001", "src/example/example/example.py")
    ]


def test_preview_and_round_trip_preserve_bytes_and_mode(tmp_path: Path) -> None:
    existing = tmp_path / "node.py"
    previous = b"\xef\xbb\xbfprint('original')\r\n"
    existing.write_bytes(previous)
    existing.chmod(0o750)
    deletion = tmp_path / "config.yaml"
    deletion.write_bytes(b"rate: 1\r\n")

    preview = preview_changes(
        tmp_path,
        {
            "new_pkg/config/default.yaml": b"rate: 4\n",
            "node.py": b"print('changed')\n",
            "config.yaml": None,
        },
    )
    assert "--- a/node.py\n+++ b/node.py\n" in preview.diff
    assert "+++ /dev/null\n" in preview.diff
    assert "--- /dev/null\n+++ b/new_pkg/config/default.yaml\n" in preview.diff
    assert len(preview.digest) == 64
    assert existing.read_bytes() == previous
    assert not (tmp_path / ".lens").exists()

    token = apply_preview(preview, expected_digest=preview.digest)
    assert existing.read_bytes() == b"print('changed')\n"
    assert existing.stat().st_mode & 0o777 == 0o750
    assert not deletion.exists()
    assert (tmp_path / "new_pkg/config/default.yaml").read_bytes() == b"rate: 4\n"
    assert (tmp_path / ".lens/backups" / token).stat().st_mode & 0o777 == 0o700

    undo_patch(tmp_path, token)
    assert existing.read_bytes() == previous
    assert existing.stat().st_mode & 0o777 == 0o750
    assert deletion.read_bytes() == b"rate: 1\r\n"
    assert not (tmp_path / "new_pkg").exists()
    with pytest.raises(PatchConflictError):
        undo_patch(tmp_path, token)


def test_mismatched_approval_and_stale_preview_leave_all_files_untouched(
    tmp_path: Path,
) -> None:
    first, last = tmp_path / "first.py", tmp_path / "last.py"
    first.write_bytes(b"one = 1\n")
    last.write_bytes(b"two = 2\n")
    preview = preview_changes(
        tmp_path, {"first.py": b"one = 3\n", "last.py": b"two = 4\n"}
    )
    with pytest.raises(PatchConflictError):
        apply_preview(preview, expected_digest="0" * 64)
    assert not (tmp_path / ".lens").exists()
    last.write_bytes(b"two = 5\n")
    with pytest.raises(PatchConflictError):
        apply_preview(preview, expected_digest=preview.digest)
    assert first.read_bytes() == b"one = 1\n"
    assert last.read_bytes() == b"two = 5\n"


def test_undo_refuses_to_overwrite_a_subsequent_user_edit(tmp_path: Path) -> None:
    first, last = tmp_path / "first.py", tmp_path / "last.py"
    first.write_bytes(b"one = 1\n")
    last.write_bytes(b"two = 2\n")
    preview = preview_changes(
        tmp_path, {"first.py": b"one = 3\n", "last.py": b"two = 4\n"}
    )
    token = apply_preview(preview, expected_digest=preview.digest)
    last.write_bytes(b"two = 5\n")
    with pytest.raises(PatchConflictError):
        undo_patch(tmp_path, token)
    assert first.read_bytes() == b"one = 3\n"
    assert last.read_bytes() == b"two = 5\n"


@pytest.mark.parametrize(
    "relative",
    [
        "../outside.py",
        "/tmp/direct.py",
        "./local.py",
        "a//b.py",
        "a\\b.py",
        ".git/config",
        "nested/.env.prod",
        "nested/client.key",
        ".lens/backups/trick.py",
    ],
)
def test_preview_rejects_paths_outside_the_authoring_scope(
    tmp_path: Path, relative: str
) -> None:
    with pytest.raises(PatchSafetyError):
        preview_changes(tmp_path, {relative: b"value = 1\n"})


def test_rejects_symlinks_and_hardlinks_without_reading_outside_data(
    tmp_path: Path,
) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    outside = tmp_path / "outside.py"
    outside.write_bytes(b"value = 1\n")
    (workspace / "directory").symlink_to(tmp_path, target_is_directory=True)
    (workspace / "linked.py").symlink_to(outside)
    os.link(outside, workspace / "hardlink.py")
    for relative in ("directory/outside.py", "linked.py", "hardlink.py"):
        with pytest.raises(PatchSafetyError):
            preview_changes(workspace, {relative: b"value = 2\n"})
    assert outside.read_bytes() == b"value = 1\n"


def test_apply_refuses_workspace_with_replaced_directory_identity(
    tmp_path: Path,
) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    preview = preview_changes(workspace, {"node.py": b"value = 3\n"})
    workspace.rename(tmp_path / "old-workspace")
    workspace.mkdir()
    with pytest.raises(PatchConflictError):
        apply_preview(preview, expected_digest=preview.digest)
    assert not (workspace / "node.py").exists()


def test_invalid_python_and_binary_files_are_rejected_at_preview(
    tmp_path: Path,
) -> None:
    with pytest.raises(PatchSafetyError, match="Python syntax"):
        preview_changes(tmp_path, {"node.py": b"def missing():\n"})
    (tmp_path / "record.dat").write_bytes(b"\xff\x00")
    with pytest.raises(PatchSafetyError, match="UTF-8"):
        preview_changes(tmp_path, {"record.dat": b"text\n"})


def test_transaction_rolls_back_earlier_changes_on_write_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    first, last = tmp_path / "first.py", tmp_path / "last.py"
    first.write_bytes(b"one = 1\n")
    last.write_bytes(b"two = 2\n")
    preview = preview_changes(
        tmp_path, {"first.py": b"one = 3\n", "last.py": b"two = 4\n"}
    )
    original = authoring._write_version

    def fail_last(descriptor, relative, expected, replacement, created):
        if relative.as_posix() == "last.py":
            raise OSError("synthetic storage failure")
        return original(descriptor, relative, expected, replacement, created)

    monkeypatch.setattr(authoring, "_write_version", fail_last)
    with pytest.raises(OSError, match="synthetic storage failure"):
        apply_preview(preview, expected_digest=preview.digest)
    assert first.read_bytes() == b"one = 1\n"
    assert last.read_bytes() == b"two = 2\n"


def test_concurrent_stale_apply_has_one_winner(tmp_path: Path) -> None:
    change_a = preview_changes(tmp_path, {"node.py": b"version = 1\n"})
    change_b = preview_changes(tmp_path, {"node.py": b"version = 2\n"})

    def attempt(preview):
        try:
            return apply_preview(preview, expected_digest=preview.digest)
        except PatchConflictError:
            return None

    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(attempt, [change_a, change_b]))
    assert sum(result is not None for result in results) == 1
    assert (tmp_path / "node.py").read_bytes() in (b"version = 1\n", b"version = 2\n")
