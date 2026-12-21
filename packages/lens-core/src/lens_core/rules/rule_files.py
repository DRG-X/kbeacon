"""Read explicit, bounded YAML rule definitions without executing project code."""

from collections.abc import Sequence
from pathlib import Path

from pydantic import ValidationError

from lens_core.rules import Rule
from lens_core.rules.custom import ThresholdRule
from lens_core.settings_yaml import load_local_mapping

_MAX_FILES = 32
_MAX_BYTES = 8192
_MAX_EVENTS = 64


def load_custom_rules(paths: Sequence[Path]) -> tuple[Rule, ...]:
    if len(paths) > _MAX_FILES:
        raise ValueError("Use at most 32 custom rule files")
    rules: dict[str, Rule] = {}
    for path in paths:
        try:
            definition = ThresholdRule.model_validate(
                load_local_mapping(path, max_bytes=_MAX_BYTES, max_events=_MAX_EVENTS)
            )
        except ValidationError as error:
            message = error.errors(include_input=False)[0]["msg"]
            raise ValueError(f"Invalid rule file {path.name!r}. {message}") from error
        except ValueError as error:
            raise ValueError(f"Invalid rule file {path.name!r}. {error}") from error
        if definition.id in rules:
            raise ValueError(f"Custom rule {definition.id} was defined twice")
        rules[definition.id] = definition.compile()
    return tuple(rules.values())
