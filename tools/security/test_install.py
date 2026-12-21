import hashlib
import os
import subprocess
from pathlib import Path


def test_checksum_before_install(tmp_path):
    script = Path(__file__).resolve().parents[2] / "install.sh"
    for name, body in {
        "pipx": 'echo "$@" >> calls\necho "$PWD"',
        "roslens": 'echo "$@" >> calls',
    }.items():
        target = tmp_path / name
        target.write_text("#!/bin/sh\n" + body + "\n")
        target.chmod(0o700)
    env = dict(os.environ, PATH=f"{tmp_path}:{os.environ['PATH']}")
    calls = tmp_path / "calls"
    for value in ["", "0" * 64, hashlib.sha256(script.read_bytes()).hexdigest()]:
        result = subprocess.run(["sh", script, value], cwd=tmp_path, env=env)
        if value in ("", "0" * 64):
            assert result.returncode and not calls.exists()
        else:
            assert result.returncode == 0
            assert calls.read_text().splitlines() == [
                "install roslens==0.1.0",
                "environment --value PIPX_BIN_DIR",
                "setup",
            ]
