"""Check extraction against independently labelled ROS source locations."""

import re
from collections import Counter
from pathlib import Path

from lens_core.models import CodeEntity
from lens_workspace import extract_code_graph, scan_workspace

CORPUS = Path(__file__).resolve().parents[3] / "fixtures/workspace_corpus"
EntityKey = tuple[str, str, int, int, str | None, str | None]


def _workspace(root: Path) -> dict[str, str]:
    paths: dict[str, str] = {}
    for source in sorted((CORPUS / "sources").iterdir()):
        package = f"corpus_{source.stem}"
        destination = root / package / source.name
        destination.parent.mkdir()
        destination.write_bytes(source.read_bytes())
        build_type = "ament_python" if source.suffix == ".py" else "ament_cmake"
        (destination.parent / "package.xml").write_text(
            f"""<package format="3">
  <name>{package}</name>
  <version>0.1.0</version>
  <description>Original RosLens static extraction fixture</description>
  <maintainer email="fixture@example.invalid">RosLens fixture</maintainer>
  <license>UNLICENSED</license>
  <export><build_type>{build_type}</build_type></export>
</package>
""",
            encoding="utf-8",
        )
        paths[source.name] = destination.relative_to(root).as_posix()
    return paths


def _labels(root: Path, paths: dict[str, str]) -> Counter[EntityKey]:
    expected: Counter[EntityKey] = Counter()
    for row in (CORPUS / "labels.tsv").read_text(encoding="utf-8").splitlines():
        if not row or row.startswith("#"):
            continue
        name, kind, anchor, observed_name = row.split("\t")
        path = paths[name]
        source = (root / path).read_bytes()
        matches = list(
            re.finditer(rb"(?<![a-zA-Z0-9_])" + re.escape(anchor.encode()), source)
        )
        assert len(matches) == 1, (path, anchor)
        offset = matches[0].start()
        line = source.count(b"\n", 0, offset) + 1
        col = offset - source.rfind(b"\n", 0, offset)
        if observed_name.startswith("?"):
            key = (kind, path, line, col, None, observed_name[1:])
        else:
            key = (kind, path, line, col, observed_name, None)
        expected[key] += 1
    assert {key[1] for key in expected} == set(paths.values())
    return expected


def _entity_key(item: CodeEntity) -> EntityKey:
    return (
        item.kind,
        item.file,
        item.line,
        item.col,
        item.resolved_name,
        item.name_expr if item.dynamic else None,
    )


def test_labelled_python_and_cpp_workspace_corpus(tmp_path: Path) -> None:
    paths = _workspace(tmp_path)
    expected = _labels(tmp_path, paths)
    workspace = scan_workspace(tmp_path)
    build_types = Counter(package.build_type for package in workspace.packages)
    assert len(workspace.packages) >= 15
    assert build_types["ament_python"] >= 7
    assert build_types["ament_cmake"] >= 7
    assert workspace.issues == ()

    graph = extract_code_graph(workspace)
    assert graph.issues == ()
    observed = Counter(map(_entity_key, graph.entities))
    missing = expected - observed
    unexpected = observed - expected
    kinds = sorted({key[0] for key in expected | observed})

    def counts(entities: Counter[EntityKey]) -> Counter[str]:
        total: Counter[str] = Counter()
        for key, count in entities.items():
            total[key[0]] += count
        return total

    true_positive = counts(expected & observed)
    actual_count = counts(observed)
    labelled_count = counts(expected)
    failures = []
    print("\nEntity kind         Matched  Labelled  Observed  Precision  Recall")
    for kind in kinds:
        matched = true_positive[kind]
        precision = matched / actual_count[kind] if actual_count[kind] else 0.0
        recall = matched / labelled_count[kind] if labelled_count[kind] else 0.0
        print(
            f"{kind:18} {matched:7} {labelled_count[kind]:9} {actual_count[kind]:9}"
            f" {precision:10.3f} {recall:7.3f}"
        )
        if precision < 0.9 or recall < 0.8:
            failures.append(kind)
    assert not failures, {
        "below_threshold": failures,
        "missing": list(missing.elements()),
        "unexpected": list(unexpected.elements()),
    }

    scan = next(
        item
        for item in graph.entities
        if item.kind == "subscriber" and item.resolved_name == "/scan"
    )
    assert scan.msg_type == "sensor_msgs/msg/LaserScan"
    assert scan.qos is not None and scan.qos.reliability == "best_effort"
