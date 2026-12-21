"""Explicitly build pinned ROS documentation snapshots. Queries are local only."""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import stat
from collections import Counter
from functools import lru_cache
from hashlib import sha256
from pathlib import Path
from tempfile import NamedTemporaryFile
from textwrap import wrap
from urllib.request import HTTPRedirectHandler, build_opener

from lens_core.models import Contract

SOURCES = json.loads(Path(__file__).with_name("doc_sources.json").read_bytes())
SOURCE_LIMIT = 256 * 1024
INDEX_LIMIT = 2 * 1024 * 1024
ATTRIBUTION = (
    "ROS 2 Documentation contributors, CC BY 4.0 "
    "(https://creativecommons.org/licenses/by/4.0/). Excerpt, formatting adapted."
)
STOP = frozenset(
    "the and are with you can this from that for has have how why what does not ros about".split()
)


class Reference(Contract):
    id: str
    title: str
    excerpt: str
    url: str
    attribution: str


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def _fetch(url: str) -> bytes:
    with build_opener(_NoRedirect()).open(url, timeout=20) as response:
        data = response.read(SOURCE_LIMIT + 1)
    if len(data) > SOURCE_LIMIT:
        raise ValueError("Documentation source exceeds size limit")
    return data


def index_path(distro: str) -> Path:
    if distro not in SOURCES:
        raise ValueError("Unsupported documentation distribution")
    root = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache")
    return root / "roslens" / "docs" / f"{distro}.json"


def _terms(text: str) -> set[str]:
    return set(re.findall(r"[a-z0-9]{3,}", text.lower(), flags=re.ASCII)) - STOP


def _chunks(text: str) -> list[str]:
    # Treat RST as data. Never run directives, includes, Sphinx or code samples.
    chunks = []
    block = ""
    for paragraph in re.split(r"\n\s*\n", text):
        if paragraph.lstrip().startswith(("..", "* -", "**Area:")) or (
            paragraph.startswith((" ", "\t"))
            and not paragraph.lstrip().startswith("* ")
        ):
            continue
        # Standalone table headings have no meaning without the omitted rows.
        if paragraph.strip().endswith(":*"):
            continue
        lines = [
            line.strip(" *")
            for line in paragraph.splitlines()
            if not re.fullmatch(r"[=~^#*+|: \-]+", line)
        ]
        prose = " ".join(lines).replace("`", "").replace("*", "")
        prose = re.sub(r":[a-z]+:([^<>]+?)\s*<[^>]+>", r"\1", prose)
        prose = re.sub(r"\s*<[^>]+>_+", "", prose)
        for sentence in re.split(r"(?<=[.!?])\s+", prose):
            for part in wrap(sentence, width=610):
                if len(block) + len(part) >= 620:
                    chunks.append(block)
                    block = ""
                block = (block + " " + part).strip()
    if block:
        chunks.append(block)
    return chunks


def build(distro: str) -> bytes:
    source = SOURCES[distro]
    rows = []
    for path, digest in source["files"].items():
        url = f"https://raw.githubusercontent.com/ros2/ros2_documentation/{source['revision']}/{path}"
        data = _fetch(url)
        if sha256(data).hexdigest() != digest:
            raise ValueError(f"Source digest mismatch for {path}")
        page = path.removeprefix("source/").removesuffix(".rst")
        title = page.split("/")[-1].replace("-", " ")
        title = {
            "About Quality of Service Settings": "Quality of Service (QoS)",
            "Managed Nodes": "Managed lifecycle nodes",
            "About Tf2": "About tf2",
            "ROS2 Tracing Trace and Analyze": "ROS 2 tracing and analysis",
        }.get(title, title)
        parts = _chunks(data.decode("utf-8"))
        if not parts:
            raise ValueError(f"No prose in {path}")
        for i, part in enumerate(parts):
            ref = Reference(
                id=f"doc-{distro}-{digest[:16]}-{i}",
                title=title,
                url=f"https://docs.ros.org/en/{distro}/{page}.html",
                excerpt=part,
                attribution=ATTRIBUTION,
            )
            rows.append([ref.model_dump(), sorted(_terms(title + " " + part))])
    return json.dumps(rows, sort_keys=True, separators=(",", ":")).encode()


def refresh(distro: str) -> int:
    path = index_path(distro)
    raw = build(distro)
    if (
        len(raw) > INDEX_LIMIT
        or sha256(raw).hexdigest() != SOURCES[distro]["index_sha256"]
    ):
        raise ValueError(f"Unexpected {distro} index. Check the pinned snapshot.")
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with NamedTemporaryFile(dir=path.parent, delete=False) as temp:
        try:
            temp.write(raw)
            temp.flush()
            os.replace(temp.name, path)
        finally:
            Path(temp.name).unlink(missing_ok=True)
    return len(json.loads(raw))


@lru_cache(maxsize=8)
def _load(path: Path, inode: int, modified: int, digest: str):
    with path.open("rb") as stream:
        raw = stream.read(INDEX_LIMIT + 1)
    if len(raw) > INDEX_LIMIT or sha256(raw).hexdigest() != digest:
        return [], {}
    rows = json.loads(raw)
    frequency = Counter(token for _, terms in rows for token in terms)
    # Binary term frequencies and inverse document frequency. Sparse vectors
    # keep the index inspectable and avoid a model download or inference API.
    weights = {
        token: (1 + math.log(len(rows) / count)) ** 2
        for token, count in frequency.items()
    }
    vectors = [
        (
            Reference.model_validate(ref),
            frozenset(terms),
            math.sqrt(sum(weights[t] for t in terms)),
        )
        for ref, terms in rows
        if terms
    ]
    return vectors, weights


def search(
    query: str, distro: str | None, *, pages: frozenset[str] | None = None
) -> list[Reference]:
    if not distro or distro not in SOURCES:
        return []
    path = index_path(distro)
    try:
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_size > INDEX_LIMIT:
            return []
        rows, weights = _load(
            path, info.st_ino, info.st_mtime_ns, SOURCES[distro]["index_sha256"]
        )
    except OSError:
        return []
    terms = _terms(query)
    # The query norm is constant over all rows.
    ranked = []
    for ref, vector, norm in rows:
        if pages is not None and ref.url.rsplit("/", 1)[-1] not in pages:
            continue
        overlap = terms & vector
        if not overlap:
            continue
        score = sum(weights[t] for t in sorted(overlap)) / norm
        if overlap & _terms(ref.title):
            score *= 3
        if overlap & _terms(ref.excerpt):
            score *= 2
        if ref.id.endswith("-0"):
            score *= 1.6
        ranked.append((score, ref))
    return [ref for _, ref in sorted(ranked, key=lambda row: -row[0])[:3]]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--distro", choices=sorted(SOURCES))
    args = parser.parse_args()
    for distro in [args.distro] if args.distro else SOURCES:
        try:
            count = refresh(distro)
        except (ValueError, OSError) as exc:
            parser.exit(1, f"Cannot refresh {distro} documentation. {exc}\n")
        print(f"{distro} indexed {count} cited excerpts in {index_path(distro)}")


if __name__ == "__main__":
    main()
