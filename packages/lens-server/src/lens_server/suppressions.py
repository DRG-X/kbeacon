"""Apply expiring local decisions while preserving underlying finding evidence."""

from collections.abc import Iterable
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal

from lens_core.models import Contract, Evidence, Finding
from lens_core.settings_yaml import load_local_mapping
from pydantic import AwareDatetime, ConfigDict, Field, ValidationError, field_validator


class FindingSuppression(Contract):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)

    rule_id: str = Field(pattern=r"^[A-Z][A-Z0-9_-]{1,63}$")
    entity: str = Field(min_length=1, max_length=256)
    reason: str = Field(min_length=1, max_length=320)
    expires_at: AwareDatetime

    @field_validator("entity", "reason")
    @classmethod
    def visible_text(cls, value: str) -> str:
        if value != value.strip() or not value.isprintable():
            raise ValueError(
                "Use printable text without leading or trailing whitespace"
            )
        return value

    @field_validator("expires_at", mode="before")
    @classmethod
    def expiry_timestamp(cls, value: object) -> object:
        if isinstance(value, str):
            normalized = (
                value.removesuffix("Z") + "+00:00" if value.endswith("Z") else value
            )
            try:
                return datetime.fromisoformat(normalized)
            except ValueError as error:
                raise ValueError(
                    "Use an ISO timestamp with an explicit UTC offset"
                ) from error
        return value


class _SuppressionFile(Contract):
    model_config = ConfigDict(extra="forbid", strict=True)

    version: Literal[1]
    suppressions: list[FindingSuppression] = Field(max_length=128)


def load_suppressions(path: Path | None) -> tuple[FindingSuppression, ...]:
    if path is None:
        return ()
    try:
        document = load_local_mapping(path, max_bytes=32 * 1024, max_events=2048)
        if type(document.get("version")) is not int:
            raise ValueError("Set the suppression format version to the integer 1")
        rules = _SuppressionFile.model_validate(document).suppressions
    except ValidationError as error:
        message = error.errors(include_input=False)[0]["msg"]
        raise ValueError(
            f"Invalid suppression file {path.name!r}. {message}"
        ) from error
    except ValueError as error:
        raise ValueError(f"Invalid suppression file {path.name!r}. {error}") from error
    if len({(item.rule_id, item.entity) for item in rules}) != len(rules):
        raise ValueError(
            "Each rule and entity pair may appear once in the suppression file"
        )
    return tuple(rules)


def apply_suppressions(
    findings: Iterable[Finding],
    suppressions: tuple[FindingSuppression, ...],
    *,
    at: datetime | None = None,
) -> list[Finding]:
    if not suppressions:
        return list(findings)
    now = at if at is not None else datetime.now(timezone.utc)
    active = {
        (item.rule_id, item.entity): item
        for item in suppressions
        if item.expires_at > now
    }
    result = []
    for finding in findings:
        choice = next(
            (
                active[(finding.rule_id, entity)]
                for entity in finding.entities
                if (finding.rule_id, entity) in active
            ),
            None,
        )
        if choice is None or finding.status not in {"open", "ack"}:
            result.append(finding)
            continue
        evidence = Evidence(
            id=f"{finding.id}:suppression",
            kind="text",
            payload={
                "entity": choice.entity,
                "reason": choice.reason,
                "expires_at": choice.expires_at.isoformat(),
            },
        )
        result.append(
            finding.model_copy(
                update={"status": "muted", "evidence": [*finding.evidence, evidence]}
            )
        )
    return result
