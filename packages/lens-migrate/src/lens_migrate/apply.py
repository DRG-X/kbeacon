"""Apply a reviewed deterministic migration on a separate Git branch."""

import os
import re
import subprocess
from dataclasses import dataclass
from hmac import compare_digest
from pathlib import Path

from lens_workspace.authoring import (
    PatchConflictError,
    PatchPreview,
    apply_preview,
    preview_changes,
)

from lens_migrate.planner import MigrationPlan, plan_changes
from lens_migrate.report import _inline, render_report

_REPORT = "MIGRATION_REPORT.md"


@dataclass(frozen=True)
class MigrationPatch:
    plan: MigrationPlan
    patch: PatchPreview


def prepare_migration(root: Path, source: str, target: str) -> MigrationPatch:
    root = root.resolve(strict=True)
    plan, replacements, originals = plan_changes(root, source, target)
    if not replacements:
        raise PatchConflictError("This migration has no deterministic source changes")
    changed = "\n".join(f"- `{_inline(item.path)}`" for item in plan.diffs)
    replacements[_REPORT] = (
        render_report(plan) + f"\n## Source edits in this patch\n\n{changed}\n"
    ).encode()
    return MigrationPatch(
        plan, preview_changes(root, replacements, expected_files=originals)
    )


def _git(root: Path, *args: str) -> str:
    env = {
        key: value
        for key, value in os.environ.items()
        if key
        not in {
            "GIT_DIR",
            "GIT_WORK_TREE",
            "GIT_COMMON_DIR",
            "GIT_INDEX_FILE",
            "GIT_OBJECT_DIRECTORY",
        }
    }
    try:
        result = subprocess.run(
            ["git", "-C", str(root), *args],
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=True,
            timeout=10,
            env=env,
        )
    except (OSError, subprocess.SubprocessError) as error:
        raise PatchConflictError(
            f"Git could not complete migration step {args[0]}"
        ) from error
    return result.stdout.strip()


def apply_migration(preview: MigrationPatch, digest: str) -> tuple[str, str]:
    if not re.fullmatch(r"[a-f0-9]{64}", digest) or not compare_digest(
        preview.patch.digest, digest
    ):
        raise PatchConflictError(
            "The migration approval digest does not match the reviewed patch"
        )
    root = preview.patch.root
    if Path(_git(root, "rev-parse", "--show-toplevel")).resolve() != root:
        raise PatchConflictError("Select the Git workspace root for migration")
    if _git(root, "status", "--porcelain", "--untracked-files=normal"):
        raise PatchConflictError(
            "Commit or set aside workspace changes before creating a migration branch"
        )
    branch = f"roslens/migrate-{preview.plan.from_distro}-{preview.plan.to_distro}-{digest[:12]}"
    _git(root, "switch", "-c", branch)
    try:
        if _git(root, "branch", "--show-current") != branch:
            raise PatchConflictError(
                "The active Git branch changed during migration preparation"
            )
        if _git(root, "status", "--porcelain", "--untracked-files=normal"):
            raise PatchConflictError(
                "The migration branch has unexpected workspace changes"
            )
        token = apply_preview(preview.patch, expected_digest=digest)
    except ValueError as error:
        raise PatchConflictError(
            f"{error}. The migration branch is {branch}."
        ) from error
    return branch, token
