import base64
import hashlib
import io
import json
import zipfile
from pathlib import Path
from urllib.error import HTTPError

import image_notices as notices
import pytest
from os_sbom import inventory


def digest(data):
    return hashlib.sha256(data).hexdigest()


def sample():
    capture = {
        "packages": [
            dict(
                name=name,
                version="1",
                architecture="all",
                source=name,
                source_version="1",
                copyright=base64.b64encode(b"old\xff").decode()
                if name == "a"
                else None,
            )
            for name in "abc"
        ],
        "common": {"MIT": "YWJj"},
    }
    sbom = inventory(
        [f"{n}\t1\tall\tinstalled" for n in "abc"], image="image", revision="sha"
    )
    manifest = {
        "installed_packages": 3,
        "conventional_copyright_files": 1,
        "missing_copyright_file_packages": [
            {
                "name": "b",
                "version": "1",
                "architecture": "all",
                "upstream_release": {
                    "repository": "https://github.com/colcon/colcon-bash",
                    "commit": "a" * 40,
                    "notices": {"LICENSE": digest(b"license")},
                },
            },
            {
                "name": "c",
                "version": "1",
                "architecture": "all",
                "notice_members": [
                    {
                        "archive": "c.tar.gz",
                        "path": "c/LICENSE",
                        "sha256": digest(b"license"),
                    }
                ],
            },
        ],
    }
    return capture, sbom, manifest


def test_reproducible_package_associations_and_deduplication():
    capture, sbom, manifest = sample()
    urls = []

    def read(url):
        urls.append(url)
        return b"license"

    data = notices.bundle(capture, sbom, manifest, read)
    assert len(urls) == 1 and urls[0].endswith("/" + "a" * 40 + "/LICENSE")
    capture["packages"].reverse()
    assert data == notices.bundle(capture, sbom, manifest, read)
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        index = json.loads(archive.read("index.json"))
        a, b, c = index["packages"]
        assert b["notices"] == c["notices"]
        assert archive.read(a["notices"][0]) == b"old\xff"
        assert archive.read(index["common"]["MIT"]) == b"abc"
        assert archive.read(b["notices"][0]) == b"license"
        assert index["image"] == sbom["metadata"]["component"]


def test_platform_inventory_uses_its_actual_notice_totals():
    capture, _, manifest = sample()
    capture["packages"].append(
        dict(
            name="platform-library",
            version="1",
            architecture="arm64",
            source="platform-library",
            source_version="1",
            copyright=base64.b64encode(b"ARM notice").decode(),
        )
    )
    sbom = inventory(
        [
            *(f"{n}\t1\tall\tinstalled" for n in "abc"),
            "platform-library\t1\tarm64\tinstalled",
        ],
        image="image",
        revision="sha",
    )
    data = notices.bundle(capture, sbom, manifest, lambda url: b"license")
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        index = json.loads(archive.read("index.json"))
        assert index["notice_coverage"] == {
            "installed_packages": 4,
            "conventional_copyright_files": 2,
            "supplemented_packages": 2,
        }
        assert archive.read(index["packages"][-1]["notices"][0]) == b"ARM notice"

    capture["packages"][-1]["copyright"] = None
    with pytest.raises(ValueError, match="Unreviewed.*platform-library"):
        notices.bundle(capture, sbom, manifest, lambda url: b"license")


@pytest.mark.parametrize(
    "change",
    [
        "version",
        "architecture",
        "missing",
        "extra",
        "duplicate",
        "digest",
        "repository",
        "unexpected",
        "empty",
    ],
)
def test_fail_closed(change):
    capture, sbom, manifest = sample()
    rows = capture["packages"]
    packages = manifest["missing_copyright_file_packages"]
    if change in ("version", "architecture"):
        packages[1][change] = "changed"
    elif change == "missing":
        rows.pop()
    elif change == "extra":
        sbom["components"].pop()
    elif change == "duplicate":
        rows[0] = rows[1]
    elif change == "digest":
        packages[1]["notice_members"][0]["sha256"] = "0" * 64
    elif change == "repository":
        packages[0]["upstream_release"]["repository"] = "https://example.com/colcon/a"
    elif change == "unexpected":
        rows[0]["copyright"], rows[1]["copyright"] = None, rows[0]["copyright"]
    elif change == "empty":
        rows[0]["copyright"] = ""
    with pytest.raises(ValueError):
        notices.bundle(capture, sbom, manifest, lambda url: b"license")


def test_hash_checked_header_only():
    header = b"# Copyright example\n# POSSIBILITY OF SUCH DAMAGE.\n"
    data = header + b"\nimport sys\n"
    assert notices.header(data, digest(data), "Copyright example") == header
    for invalid in (b"print()\n" + data, data[:20], data.replace(b"example", b"else")):
        with pytest.raises(ValueError):
            notices.header(invalid, digest(invalid), "Copyright example")
    with pytest.raises(ValueError):
        notices.header(data, "0" * 64, "Copyright example")


def test_release_manifest_pins_all_upstream_requests():
    evidence = json.loads(
        (Path(__file__).parents[2] / "docs/image-notice-evidence.json").read_text()
    )
    packages = evidence["missing_copyright_file_packages"]
    assert len(packages) == 25
    sources = notices.sources(packages)
    assert len(sources) == 11
    for package in packages:
        for member in package.get("notice_members", []):
            assert member["sha256"] in sources


@pytest.mark.parametrize("status, attempts", [(503, 3), (302, 1), (404, 1)])
def test_download_retries_only_transient_http_failures(monkeypatch, status, attempts):
    url = "https://raw.githubusercontent.com/colcon/colcon-bash/example/LICENSE"
    requests = []
    delays = []

    class Opener:
        def open(self, address, timeout):
            requests.append((address, timeout))
            if status == 503 and len(requests) == 3:
                return io.BytesIO(b"license")
            raise HTTPError(address, status, "synthetic response", None, None)

    monkeypatch.setattr(
        notices.urllib.request, "build_opener", lambda handler: Opener()
    )
    monkeypatch.setattr(notices.time, "sleep", delays.append)
    if status == 503:
        assert notices.download(url) == b"license"
        assert delays == [1, 2]
    else:
        with pytest.raises(HTTPError) as error:
            notices.download(url)
        assert error.value.code == status
        assert not delays
    assert requests == [(url, 30)] * attempts
