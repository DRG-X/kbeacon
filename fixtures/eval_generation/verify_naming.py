"""Verify source naming conventions through the generated package build path."""

import json
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

_MANIFEST = """<package format="3">
  <name>{name}</name>
  <version>0.0.0</version>
  <description>Scaffold naming fixture</description>
  <maintainer email="fixture@example.test">Fixture</maintainer>
  <license>Apache-2.0</license>
  <export><build_type>{build_type}</build_type></export>
</package>
"""
_STAGES = ["lint", "build", "test", "smoke", "doctor"]


def verify(root: Path, template: str, expected_source: str) -> None:
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "lens_cli.main",
            "generate",
            f"Scaffold {template} state_probe",
            "--workspace",
            str(root),
            "--verify",
            "jazzy",
            "--json",
        ],
        capture_output=True,
        text=True,
        timeout=180,
    )
    if not result.stdout:
        raise RuntimeError(result.stderr)
    output = json.loads(result.stdout)
    verification = output["verification"]
    if result.returncode or not verification["passed"]:
        raise RuntimeError(verification["log"])
    assert expected_source in {file["path"] for file in output["files"]}
    assert verification["stages"] == _STAGES, verification
    print(f"{expected_source}: passed {', '.join(verification['stages'])}", flush=True)
    print(f"Image: {verification['image']}", flush=True)


def main() -> None:
    files = {
        "cpp/package.xml": _MANIFEST.format(name="driver", build_type="ament_cmake"),
        "cpp/src/MotorDriver.cpp": "int motor();\n",
        "cpp/src/PowerSource.cpp": "int power();\n",
        "py/package.xml": _MANIFEST.format(name="control", build_type="ament_python"),
        "py/control/pulseCount.py": "pulse = 1\n",
        "py/control/baseLimit.py": "limit = 3\n",
    }
    with TemporaryDirectory(prefix="roslens-scaffold-naming-") as directory:
        root = Path(directory)
        for name, content in files.items():
            path = root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding="utf-8")
        verify(root, "node_py", "src/state_probe/state_probe/stateProbe.py")
        verify(root, "node_cpp", "src/state_probe/src/StateProbe.cpp")
        assert {
            path.relative_to(root).as_posix(): path.read_text(encoding="utf-8")
            for path in root.rglob("*")
            if path.is_file()
        } == files


if __name__ == "__main__":
    main()
