"""Validate bounded scaffold proposals from an explicitly selected adapter."""

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, Protocol

from lens_core.models import Contract
from pydantic import ConfigDict, Field, ValidationError

from lens_workspace import scaffold_verify
from lens_workspace.authoring import PatchSafetyError
from lens_workspace.authoring_scaffold import (
    MAX_HEARTBEAT_CYCLE_LENGTH,
    ScaffoldLanguage,
    ScaffoldSpec,
    ScaffoldTemplate,
    render_scaffold,
    with_workspace_conventions,
)
from lens_workspace.conventions import WorkspaceConventions
from lens_workspace.scaffold_verify import ScaffoldDistro, ScaffoldVerification

Correction = Literal["invalid_proposal", "failed_static_checks", "failed_verification"]
_CHECKS = ("lint", "build", "test", "smoke", "doctor")
_BUILD_ATTEMPTS = 3
_LONG_LINE_SUMMARY = re.compile(r"(?m)^[ \t]*\d+[ \t]+E501 line too long \(")
MAX_PROVIDER_TURNS = _BUILD_ATTEMPTS + 1


class ScaffoldProposal(Contract):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)

    template: ScaffoldTemplate
    package_name: str = Field(min_length=1, max_length=64)
    node_name: str | None = Field(default=None, min_length=1, max_length=64)
    namespace: str = Field(default="", max_length=120)
    period_ms: int = Field(default=1000, ge=1, le=86_400_000)
    language: ScaffoldLanguage | None = None
    heartbeat_text: str | None = Field(default=None, min_length=1, max_length=64)
    heartbeat_cycle_length: int | None = Field(
        default=None,
        ge=1,
        le=MAX_HEARTBEAT_CYCLE_LENGTH,
        description="Append a tick number from 1 through this value and then wrap to 1.",
    )


@dataclass(frozen=True)
class ScaffoldProviderRequest:
    prompt: str
    correction: Correction | None = None
    completed_checks: tuple[str, ...] = ()
    lint_issue: Literal["E501"] | None = None


class ScaffoldProvider(Protocol):
    maximum_turn_cost_microusd: int

    def complete(self, request: ScaffoldProviderRequest) -> object: ...


@dataclass(frozen=True)
class ScaffoldDraft:
    spec: ScaffoldSpec
    files: dict[str, bytes]
    verification: ScaffoldVerification | None = None


def draft_scaffold(
    prompt: str,
    provider: ScaffoldProvider,
    root: Path,
    conventions: WorkspaceConventions,
    *,
    verify_distro: ScaffoldDistro | None = None,
    budget_microusd: int = 0,
    directory: str | None = None,
) -> ScaffoldDraft:
    """Request typed options with bounded local and sandbox corrections."""
    if not 1 <= len(prompt) <= 512 or any(not char.isprintable() for char in prompt):
        raise PatchSafetyError("Use one scaffold request of up to 512 characters")
    price = provider.maximum_turn_cost_microusd
    if not budget_microusd and price != 0:
        raise PatchSafetyError("Scaffold provider calls require a zero-cost adapter")
    if (
        type(price) is not int
        or price < 0
        or price * MAX_PROVIDER_TURNS > budget_microusd
    ):
        raise PatchSafetyError("The scaffold request exceeds its provider allowance")
    request = ScaffoldProviderRequest(prompt)
    corrected_locally = False
    builds = 0
    while True:
        try:
            response = provider.complete(request)
        except Exception:
            raise PatchSafetyError("The scaffold provider request failed") from None
        correction: Correction = "invalid_proposal"
        try:
            proposal = ScaffoldProposal.model_validate(response)
            spec = with_workspace_conventions(
                ScaffoldSpec(**proposal.model_dump(), directory=directory),
                root,
                observed=conventions,
            )
            files = render_scaffold(spec)
            if verify_distro and f"src/{spec.package_name}/package.xml" not in files:
                raise PatchSafetyError("Verification requires a complete package")
            correction = "failed_static_checks"
            scaffold_verify.check_scaffold_sources(files)
        except (ValidationError, PatchSafetyError):
            if corrected_locally:
                raise PatchSafetyError(
                    "The generated scaffold failed its local checks after correction"
                ) from None
            corrected_locally = True
            request = ScaffoldProviderRequest(prompt, correction)
            continue
        if verify_distro is None:
            return ScaffoldDraft(spec, files)

        verification = scaffold_verify.verify_scaffold(spec, verify_distro)
        builds += 1
        if verification.passed or builds == _BUILD_ATTEMPTS:
            return ScaffoldDraft(spec, files, verification)
        request = ScaffoldProviderRequest(
            prompt,
            "failed_verification",
            tuple(check for check in _CHECKS if check in verification.stages),
            "E501"
            if "lint" not in verification.stages
            and _LONG_LINE_SUMMARY.search(verification.log)
            else None,
        )
