"""Hermetic tests for source mirror coverage and integrity."""

import gzip
import hashlib
import io
import json
import zipfile

import image_sources as sources
import pytest
from image_notices import bundle
from test_image_notices import sample


def digest(data):
    return hashlib.sha256(data).hexdigest()


def notices():
    capture, sbom, manifest = sample()
    for package in capture["packages"]:
        package.update(source="example", source_version="1:2-3")
    return bundle(capture, sbom, manifest, lambda url: b"license")


def sample_index():
    files = {
        "example_2-3.dsc": b"metadata",
        "example_2.orig.tar.gz": b"upstream",
        "example_2-3.debian.tar.xz": b"patches",
    }
    body = "Package: example\nVersion: 1:2-3\nDirectory: pool/main/e/example\nChecksums-Sha256:\n"
    for filename, data in files.items():
        body += f" {digest(data)} {len(data)} {filename}\n"
    return body, files


def test_deduplicates_and_verifies_exact_source(tmp_path):
    body, files = sample_index()
    index = sources.notice_index(notices())
    report = sources.plan(index, [("ros", io.StringIO(body))])
    assert len(report["packages"]) == 3
    assert len(report["files"]) == 3
    assert not report["missing"]
    requests = []

    def read(url):
        requests.append(url)
        return io.BytesIO(files[url.split("/")[-1]])

    sources.check(report, tmp_path, read)
    sources.check(report, tmp_path)
    assert len(requests) == 3
    assert all(
        url.startswith("https://packages.ros.org/ros2/ubuntu/pool/") for url in requests
    )
    patch = next(tmp_path.rglob("*.debian.tar.xz"))
    patch.write_bytes(b"garbage")
    with pytest.raises(ValueError):
        sources.check(report, tmp_path)
    patch.unlink()
    with pytest.raises(FileNotFoundError):
        sources.check(report, tmp_path)


def test_version_including_epoch_is_mandatory(tmp_path):
    index = sources.notice_index(notices())
    body, _ = sample_index()
    report = sources.plan(index, [("noble", io.StringIO(body.replace("1:2-3", "2-3")))])
    assert report["missing"] == [["example", "1:2-3"]]
    with pytest.raises(ValueError, match="missing"):
        sources.check(report, tmp_path)


@pytest.mark.parametrize(
    "bad", ["../evil", "/etc/passwd", "file:evil", "a?b", "%2e%2e", ".."]
)
def test_unsafe_paths_rejected(bad):
    body, _ = sample_index()
    for good in ("main", "example_2.orig.tar.gz"):
        with pytest.raises(ValueError):
            sources.plan(
                sources.notice_index(notices()),
                [("ros", io.StringIO(body.replace(good, bad)))],
            )


def test_invalid_source_records():
    body, files = sample_index()
    for bad in (
        body.replace(".dsc", ".other"),
        body.replace("Checksums-Sha256:", "Files:"),
        body.replace("2-3.debian.tar.xz", "2.orig.tar.gz"),
        body.replace("pool/", "x/"),
        body.replace(digest(b"patches"), "abc"),
        body + body.splitlines(keepends=True)[-1],
        body + "\n" + body.replace(digest(b"metadata"), digest(b"modified")),
    ):
        with pytest.raises(ValueError):
            sources.plan(sources.notice_index(notices()), [("noble", io.StringIO(bad))])


def test_fails_closed_on_wrong_bytes_or_symlink(tmp_path):
    body, _ = sample_index()
    report = sources.plan(
        sources.notice_index(notices()), [("noble", io.StringIO(body))]
    )
    for data in (b"wrong", b"metadata!", b""):
        with pytest.raises(ValueError):
            sources.check(report, tmp_path, lambda url: io.BytesIO(data))
        assert not list(tmp_path.rglob("*.dsc"))
    tmp_path = tmp_path / "fresh"
    tmp_path.mkdir()
    (tmp_path / "ubuntu").symlink_to(tmp_path.parent, target_is_directory=True)
    with pytest.raises(ValueError):
        sources.check(report, tmp_path, lambda url: io.BytesIO(b"metadata"))


def test_notice_archive_must_be_intact():
    raw = notices()
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        index = json.loads(z.read("index.json"))
    for key in ("source_version", "notices"):
        index["packages"][0][key] = None
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr("index.json", json.dumps(index))
        with pytest.raises(ValueError):
            sources.notice_index(buf.getvalue())


def test_signed_index_digest_and_size(tmp_path):
    path = tmp_path / "Sources.gz"
    data = gzip.compress(sample_index()[0].encode())
    path.write_bytes(data)
    release = f"SHA256:\n {digest(data)} {len(data)} main/source/Sources.gz\n"
    sources.validate_index(path, release, "main/source/Sources.gz")
    for bad in (
        release.replace("SHA256", "MD5Sum"),
        release.replace(digest(data), "0" * 64),
        release.replace(str(len(data)) + " main", "1 main"),
    ):
        with pytest.raises(ValueError):
            sources.validate_index(path, bad, "main/source/Sources.gz")
