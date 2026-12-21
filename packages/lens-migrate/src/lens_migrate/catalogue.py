"""Load the bundled migration evidence and detector definitions."""

import json
from dataclasses import dataclass, field
from importlib.resources import files
from typing import Literal

SUPPORTED_PAIRS = (("humble", "jazzy"), ("jazzy", "lyrical"))
Disposition = Literal["auto_fixable", "needs_review", "manual"]


@dataclass(frozen=True)
class Detector:
    syntax: str
    symbols: tuple[str, ...]
    query: str = ""
    replacements: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class CatalogueEntry:
    id: str
    title: str
    kind: str
    detect: Detector
    disposition: Disposition
    fix: str
    confidence: float
    source_url: str
    distro_range: tuple[str, str]
    recommendation: str


def load_catalogue(from_distro: str, to_distro: str) -> tuple[CatalogueEntry, ...]:
    """Read the JSON-compatible YAML subset bundled with the private package."""
    pair = (from_distro, to_distro)
    if pair not in SUPPORTED_PAIRS:
        supported = ", ".join(f"{start} to {end}" for start, end in SUPPORTED_PAIRS)
        raise ValueError(
            f"Unsupported migration {from_distro} to {to_distro}. Supported pairs: {supported}."
        )
    path = (
        files("lens_migrate")
        / "kb"
        / "api_changes"
        / f"{from_distro}__{to_distro}.yaml"
    )
    entries: list[CatalogueEntry] = []
    for row in json.loads(path.read_text(encoding="utf-8")):
        detector = row.pop("detect")
        detector["symbols"] = tuple(detector["symbols"])
        row["distro_range"] = tuple(row["distro_range"])
        entry = CatalogueEntry(detect=Detector(**detector), **row)
        if entry.distro_range != pair or not entry.source_url.startswith("https://"):
            raise ValueError(
                f"Invalid distro range or missing HTTPS source for {entry.id}"
            )
        entries.append(entry)
    return tuple(entries)
