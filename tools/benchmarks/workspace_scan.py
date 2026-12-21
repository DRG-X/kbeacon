"""Measure the inventory and code graph on a synthetic 100-package workspace."""

from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter

from lens_workspace import extract_code_graph, scan_workspace

SOURCES = Path(__file__).resolve().parents[2] / "fixtures/workspace_corpus/sources"


def main() -> None:
    sources = sorted(
        path for path in SOURCES.iterdir() if path.suffix in {".py", ".cpp"}
    )
    with TemporaryDirectory(prefix="roslens-scan-scale-") as directory:
        root = Path(directory)
        for index in range(100):
            source = sources[index % len(sources)]
            package = f"fixture_{index:03d}"
            target = root / "src" / package
            target.mkdir(parents=True)
            (target / source.name).write_bytes(source.read_bytes())
            build = "ament_python" if source.suffix == ".py" else "ament_cmake"
            (target / "package.xml").write_text(
                f'<package format="3"><name>{package}</name><version>0.1.0</version>'
                "<description>Static extraction fixture</description>"
                '<maintainer email="fixture@example.invalid">Fixture</maintainer>'
                "<license>UNLICENSED</license>"
                f"<export><build_type>{build}</build_type></export></package>\n",
                encoding="utf-8",
            )

        for _ in range(5):
            start = perf_counter()
            scan = scan_workspace(root)
            scanned = perf_counter()
            graph = extract_code_graph(scan)
            finished = perf_counter()
            if len(scan.packages) != 100 or scan.issues or graph.issues:
                raise RuntimeError("The fixture must scan 100 packages without issues")
            elapsed = scanned - start
            print(
                f"{len(scan.packages)} packages, {len(scan.files)} files, "
                f"{len(graph.entities)} entities, {elapsed * 1000:.3f} ms scan, "
                f"{(finished - start) * 1000:.3f} ms with extraction"
            )
            if elapsed >= 20:
                raise RuntimeError(
                    "The workspace inventory must complete in under 20 s"
                )


if __name__ == "__main__":
    main()
