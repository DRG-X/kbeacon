"""Opt-in OS credentials. Never load fallback file stores or expose a read route."""

import importlib
import os
import sys


def _backend():
    # Instantiate the native backend directly. The global backend may be plaintext.
    if sys.platform == "darwin":
        module, name = "macOS", "Keyring"
    elif sys.platform == "win32":
        module, name = "Windows", "WinVaultKeyring"
    elif sys.platform.startswith("linux"):
        module, name = "SecretService", "Keyring"
    else:
        raise RuntimeError("Unsupported keyring")
    return getattr(importlib.import_module("keyring.backends." + module), name)()


def read_key(provider: str) -> str | None:
    value = os.environ.get(provider.upper() + "_API_KEY")
    if value or os.environ.get("ROSLENS_KEYRING") != "1":
        return value or None
    try:
        return _backend().get_password("RosLens", provider)
    except Exception:
        return None


def change_key(provider: str, value: str | None) -> bool:
    try:
        store = _backend()
        if value is None:
            store.delete_password("RosLens", provider)
        else:
            store.set_password("RosLens", provider, value)
        return True
    except Exception:
        return False
