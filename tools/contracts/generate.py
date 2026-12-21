"""Generate the checked-in API contracts from Python models and routes."""

import argparse
import json
import subprocess
import tempfile
from pathlib import Path

from lens_core.branding import PRODUCT_NAME
from lens_core.models import (
    Action,
    BagIndex,
    ClockState,
    CodeEntity,
    CodeRef,
    Endpoint,
    Evidence,
    Finding,
    Fix,
    HostState,
    Node,
    QoS,
    Service,
    Snapshot,
    TfFrame,
    TfSnapshot,
    Topic,
    TopicStats,
)
from lens_server.app import app
from pydantic.json_schema import models_json_schema

ROOT = Path(__file__).resolve().parents[2]
GENERATED = ROOT / "tools" / "contracts" / "generated"
WEB = ROOT / "packages" / "web"
ARTIFACTS = {
    "core.schema.json": GENERATED / "core.schema.json",
    "openapi.json": GENERATED / "openapi.json",
    "api.ts": WEB / "src" / "generated" / "api.ts",
}
CORE_MODELS = (
    Action,
    BagIndex,
    ClockState,
    CodeEntity,
    CodeRef,
    Endpoint,
    Evidence,
    Finding,
    Fix,
    HostState,
    Node,
    QoS,
    Service,
    Snapshot,
    TfFrame,
    TfSnapshot,
    Topic,
    TopicStats,
)


def write_json(path: Path, data: object) -> None:
    path.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def generate(directory: Path) -> None:
    references, core_schema = models_json_schema(
        [(model, "serialization") for model in CORE_MODELS],
        title=f"{PRODUCT_NAME} core contracts",
    )
    core_schema["$schema"] = "https://json-schema.org/draft/2020-12/schema"
    core_schema["$ref"] = references[(Snapshot, "serialization")]["$ref"]
    write_json(directory / "core.schema.json", core_schema)
    write_json(directory / "openapi.json", app.openapi())
    subprocess.run(
        [
            "node",
            str(WEB / "node_modules" / "openapi-typescript" / "bin" / "cli.js"),
            str(directory / "openapi.json"),
            "--output",
            str(directory / "api.ts"),
        ],
        check=True,
        cwd=WEB,
        capture_output=True,
        text=True,
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--check", action="store_true", help="Fail if generated files differ."
    )
    check = parser.parse_args().check
    stale = []

    with tempfile.TemporaryDirectory() as temporary:
        directory = Path(temporary)
        try:
            generate(directory)
        except subprocess.CalledProcessError as error:
            parser.exit(error.returncode, error.stderr or error.stdout)

        for name, destination in ARTIFACTS.items():
            generated = (directory / name).read_bytes()
            if check:
                if not destination.is_file() or destination.read_bytes() != generated:
                    stale.append(destination.relative_to(ROOT))
            else:
                destination.parent.mkdir(parents=True, exist_ok=True)
                destination.write_bytes(generated)

    if stale:
        print(
            "Regenerate contracts with: uv run --locked python tools/contracts/generate.py"
        )
        for path in stale:
            print(f"  {path}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
