"""Check first-party license metadata and bytes before signing a candidate."""

import sys
import tarfile
import zipfile
from email import message_from_bytes
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DOCUMENTS = ("LICENSE", "NOTICE")


def check_copy(name: str, data: bytes, archive: Path) -> None:
    if data != (ROOT / name).read_bytes():
        raise ValueError(f"{archive.name} contains a different {name}")


def check_wheel(path: Path) -> str:
    with zipfile.ZipFile(path) as wheel:
        (info,) = (n for n in wheel.namelist() if n.endswith(".dist-info/METADATA"))
        meta = message_from_bytes(wheel.read(info))
        if meta["License-Expression"] != "Apache-2.0" or sorted(
            meta.get_all("License-File", [])
        ) != list(DOCUMENTS):
            raise ValueError(f"{path.name} has incorrect license metadata")
        prefix = info.removesuffix("METADATA")
        for name in DOCUMENTS:
            check_copy(name, wheel.read(f"{prefix}licenses/{name}"), path)
        return meta["Name"]


def check_candidate(output: Path, expected: list[str]) -> None:
    actual = [check_wheel(path) for path in (output / "wheels").glob("*.whl")]
    if sorted(actual) != sorted(expected):
        raise ValueError(f"Unexpected wheel inventory {actual}, expected {expected}")

    action = output / "roslens-action.zip"
    with zipfile.ZipFile(action) as archive:
        for name in DOCUMENTS:
            check_copy(name, archive.read(f"roslens-action/{name}"), action)

    agent = output / "lens_agent.tar.gz"
    with tarfile.open(agent, "r:gz") as source:
        for name in DOCUMENTS:
            entry = source.extractfile(f"lens_agent/{name}")
            if entry is None:
                raise ValueError(f"Invalid {name} in agent archive")
            with entry:
                check_copy(name, entry.read(), agent)


if __name__ == "__main__":
    check_candidate(Path(sys.argv[1]), sys.argv[2:])
