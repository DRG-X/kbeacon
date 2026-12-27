"""Exercise public download preflight ordering with local transport doubles."""

import hashlib
import os
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).with_name("verify-public-release.sh")
REPO = "example/kbeacon"
TAG = "v0.1.0"
ARCHIVES = ("kbeacon-0.1.0-linux-amd64.tar.gz", "kbeacon-0.1.0-linux-arm64.tar.gz")
ARM_NOTICE = "image-notices-linux-arm64.zip"


@pytest.fixture
def mirror(tmp_path):
    assets = tmp_path / "assets"
    commands = tmp_path / "bin"
    assets.mkdir()
    commands.mkdir()
    for name in ARCHIVES:
        (assets / name).write_text(f"synthetic {name}\n")
        (assets / f"{name}.sigstore.json").write_text(f"signature for {name}")
    for arch in ("amd64", "arm64"):
        (assets / f"image-notices-linux-{arch}.zip").write_text(f"notices for {arch}")
        for kind in ("dashboard", "python", "ubuntu"):
            (assets / f"{kind}-linux-{arch}.cdx.json").write_text("synthetic inventory")
    manifest = "".join(
        f"{hashlib.sha256(path.read_bytes()).hexdigest()}  ./{path.name}\n"
        for path in sorted(assets.iterdir())
    )
    (assets / "SHA256SUMS").write_text(manifest)
    (assets / "SHA256SUMS.sigstore.json").write_text("signature for SHA256SUMS")
    stubs = {
        "curl": """
import os, shutil, sys
from pathlib import Path

url = sys.argv[-1]
name = sys.argv[sys.argv.index("--output") + 1]
assert url == "https://github.com/example/kbeacon/releases/download/v0.1.0/" + name
shutil.copyfile(Path(os.environ["STUB_RELEASE"]) / name, name)
""",
        "cosign": """
import sys
from pathlib import Path

args = sys.argv[1:]
name = args[-1]
assert args[0] == "verify-blob"
assert args[args.index("--certificate-identity") + 1] == (
    "https://github.com/example/kbeacon/.github/workflows/release-candidate.yml@refs/tags/v0.1.0"
)
assert args[args.index("--certificate-oidc-issuer") + 1] == "https://token.actions.githubusercontent.com"
assert Path(name).is_file()
assert Path(args[args.index("--bundle") + 1]).read_text() == "signature for " + name
""",
    }
    for name, source in stubs.items():
        file = commands / name
        file.write_text(f"#!{sys.executable}\n{source}")
        file.chmod(0o755)
    environment = {
        **os.environ,
        "PATH": os.pathsep.join((str(commands), os.environ["PATH"])),
        "STUB_RELEASE": str(assets),
    }
    return assets, environment


def verify(tmp_path, environment):
    return subprocess.run(
        [str(SCRIPT), REPO, TAG, "verified"],
        cwd=tmp_path,
        env=environment,
        capture_output=True,
        text=True,
        check=False,
    )


def test_verifies_both_platforms(tmp_path, mirror):
    assets, environment = mirror
    result = verify(tmp_path, environment)
    assert result.returncode == 0, result.stderr
    assert set(path.name for path in (tmp_path / "verified").iterdir()) == {
        path.name for path in assets.iterdir()
    }


@pytest.mark.parametrize(
    "failure",
    ["wrong-index-signature", "changed-archive", "missing-notices", "missing-entry"],
)
def test_removes_incomplete_download(tmp_path, mirror, failure):
    assets, environment = mirror
    if failure == "wrong-index-signature":
        (assets / "SHA256SUMS.sigstore.json").write_text("unverified")
    elif failure == "changed-archive":
        (assets / ARCHIVES[1]).write_text("changed")
    elif failure == "missing-notices":
        (assets / ARM_NOTICE).unlink()
    else:
        manifest = assets / "SHA256SUMS"
        manifest.write_text(
            "".join(
                line + "\n"
                for line in manifest.read_text().splitlines()
                if not line.endswith(f"./{ARCHIVES[1]}")
            )
        )
    assert verify(tmp_path, environment).returncode != 0
    assert not (tmp_path / "verified").exists()
