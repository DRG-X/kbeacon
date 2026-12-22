from fastapi.testclient import TestClient
from lens_server import credentials
from lens_server.app import create_app

URL = "/api/v1/settings/credential/anthropic"
ORIGIN = "http://127.0.0.1:7777"
HEADERS = {"origin": ORIGIN, "content-type": "application/octet-stream"}


def local(enabled=True):
    return TestClient(
        create_app(keyring_enabled=enabled, product_origin="https://example.invalid"),
        base_url=ORIGIN,
        client=("127.0.0.1", 54321),
    )


def test_private_storage(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setenv("ROSLENS_KEYRING", "1")
    db = {}

    class Backend:
        def get_password(self, service, provider):
            return db.get((service, provider))

        def set_password(self, service, provider, key):
            db[service, provider] = key

        def delete_password(self, service, provider):
            del db[service, provider]

    monkeypatch.setattr(credentials, "_backend", Backend)
    with local() as client:
        assert client.get("/api/v1/settings/plan").json() == {
            "plan": "Free (local)",
            "waitlist": "https://example.invalid/pricing/",
            "keyring_enabled": True,
        }
        result = client.post(URL, headers=HEADERS, content=b"synthetic-test-value")
        assert result.status_code == 204 and not result.content
        assert credentials.read_key("anthropic") == "synthetic-test-value"
        monkeypatch.setenv("ANTHROPIC_API_KEY", "override")
        assert credentials.read_key("anthropic") == "override"
        assert (
            client.post(URL, headers={**HEADERS, "x-roslens-remove": "yes"}).status_code
            == 204
        )
        assert not db


def test_refuse_without_opt_in_or_same_origin(monkeypatch):
    with local(False) as client:
        assert client.post(URL, headers=HEADERS, content=b"sample").status_code == 403

    def unavailable():
        raise RuntimeError("synthetic-test-value")

    monkeypatch.setattr(credentials, "_backend", unavailable)
    with local() as client:
        for origin in ("", "https://example.invalid"):
            assert (
                client.post(
                    URL, headers={**HEADERS, "origin": origin}, content=b"sample"
                ).status_code
                == 403
            )
        for data, status in [
            (b"", 400),
            (b"synthetic-test-value\n", 400),
            (b"x" * 4097, 413),
            (b"synthetic-test-value", 503),
        ]:
            response = client.post(URL, headers=HEADERS, content=data)
            assert response.status_code == status
            assert "synthetic-test-value" not in response.text
