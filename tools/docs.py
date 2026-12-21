"""Generate the rule catalog from canonical markdown without editing source files."""

import re
from pathlib import Path

from mkdocs.structure.files import File


def on_files(files, config):
    catalog = ["# Diagnostic rules", ""]
    family = None
    for path in sorted(Path(config["docs_dir"], "rules").glob("*.md")):
        title, _, text = path.read_text(encoding="utf-8").partition("\n")
        if not title.startswith("# " + path.stem) or not text.strip():
            raise ValueError(f"Missing heading or guidance in {path}")
        group = path.stem.split("-")[0]
        if family != group:
            catalog.extend(["", f"## {group}", ""])
            family = group
        catalog.append(f"- [{title[2:]}]({path.name})")
    files.append(File.generated(config, "rules/index.md", content="\n".join(catalog)))


def on_page_markdown(markdown, page, **kwargs):
    # Repository links outside docs are source locations in the offline guide.
    def source_link(match):
        path = match[2]
        if path.startswith("../"):
            parts = (Path(page.file.src_uri).parent / path).parts
            if parts.count("..") > len(Path(page.file.src_uri).parent.parts):
                return f"{match[1]} (`{path.removeprefix('../').removeprefix('../')}`)"
        return match[0]

    markdown = re.sub(r"\[([^\]]+)\]\(([^)]+)\)", source_link, markdown)
    if re.fullmatch(r"rules/[A-Z]+-\d+\.md", page.file.src_uri):
        title, evidence, *fix = markdown.strip().split("\n\n")
        markdown = "\n\n".join(
            [
                title,
                "## Symptom and evidence",
                evidence,
                "## Cause and next steps",
                *fix,
            ]
        )
    return markdown
