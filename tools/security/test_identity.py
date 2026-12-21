from identity import allowed


def test_identity():
    assert allowed("Dev <123+some-dev@users.noreply.github.com> 1 +0000")
    assert allowed("Dev <some-dev@users.noreply.github.com> 1 -0800")
    assert not allowed("Dev <dev@example.org> 1 +0000")
    assert not allowed("Dev <dev@users.noreply.github.com.invalid> 1 +0000")
    assert not allowed("a@example.org <dev@users.noreply.github.com> 1 +0000")


def test_only_reviewed_matches():
    import hashlib

    from review import approved

    record = {
        "SourceMetadata": {"Data": {"Git": {"file": "test"}}},
        "Raw": "sample",
        "DetectorName": "URI",
        "Verified": False,
    }
    known = {"test": {"URI": [hashlib.sha256(b"sample").hexdigest()]}}
    assert approved(record, known)
    assert not approved(dict(record, Verified=True), known)
    assert not approved(dict(record, Raw="unexpected"), known)
