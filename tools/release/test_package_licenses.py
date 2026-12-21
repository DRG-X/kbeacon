"""Guard the Apache distribution boundary and copies used by packaging tools."""

import json
import sys
from pathlib import Path
from xml.etree import ElementTree

if sys.version_info >= (3, 11):
    import tomllib
else:
    import tomli as tomllib

ROOT = Path(__file__).resolve().parents[2]
PACKAGES = ROOT / "packages"
LICENSES = {"LICENSE", "NOTICE"}


def test_distribution_license_files():
    for package in PACKAGES.iterdir():
        if not any(
            (package / f).is_file()
            for f in ("pyproject.toml", "package.json", "package.xml")
        ):
            continue
        for name in LICENSES:
            assert (package / name).read_bytes() == (ROOT / name).read_bytes(), package


def test_python_license_metadata():
    for path in [ROOT / "pyproject.toml", *PACKAGES.glob("*/pyproject.toml")]:
        project = tomllib.loads(path.read_text(encoding="utf-8"))["project"]
        assert project["license"] == "Apache-2.0", path
        assert set(project["license-files"]) == LICENSES, path


def test_node_license_metadata():
    for path in PACKAGES.glob("*/package.json"):
        package = json.loads(path.read_bytes())
        lock = json.loads(path.with_name("package-lock.json").read_bytes())
        assert package["license"] == lock["packages"][""]["license"] == "Apache-2.0", (
            path
        )
        if "files" in package:
            assert LICENSES.issubset(package["files"]), path


def test_ros_license_metadata():
    for directory in (ROOT / "fixtures", PACKAGES / "lens-agent"):
        for path in directory.rglob("package.xml"):
            if {"build", "install", "log"}.intersection(
                path.relative_to(directory).parts
            ):
                continue
            assert ElementTree.parse(path).findtext("license") == "Apache-2.0", path


def test_artifact_checks_reject_wrong_metadata_and_stale_notices(tmp_path):
    import zipfile

    import pytest
    from check_package_licenses import check_wheel

    path = tmp_path / "test.whl"
    info = "example-1.dist-info"
    for license_id, notice, error in [
        ("MIT", b"stale", "incorrect license metadata"),
        ("Apache-2.0", b"stale", "different NOTICE"),
        ("Apache-2.0", (ROOT / "NOTICE").read_bytes(), None),
    ]:
        with zipfile.ZipFile(path, "w") as wheel:
            wheel.writestr(
                f"{info}/METADATA",
                f"Name: example\nLicense-Expression: {license_id}\n"
                "License-File: LICENSE\nLicense-File: NOTICE\n",
            )
            wheel.write(ROOT / "LICENSE", f"{info}/licenses/LICENSE")
            wheel.writestr(f"{info}/licenses/NOTICE", notice)
        if error:
            with pytest.raises(ValueError, match=error):
                check_wheel(path)
        else:
            assert check_wheel(path) == "example"
