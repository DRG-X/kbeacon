from identity import allowed


def test_identity():
    assert allowed("Dev <123+some-dev@users.noreply.github.com> 1 +0000")
    assert allowed("Dev <some-dev@users.noreply.github.com> 1 -0800")
    assert not allowed("Dev <dev@example.org> 1 +0000")
    assert not allowed("Dev <dev@users.noreply.github.com.invalid> 1 +0000")
    assert not allowed("a@example.org <dev@users.noreply.github.com> 1 +0000")
