import ipaddress
import os
import socket
import webbrowser

import keyring
import keyring.backend
import platformdirs
import pytest


class MemoryKeyring(keyring.backend.KeyringBackend):
    priority = 100  # type: ignore[assignment]

    def __init__(self):
        super().__init__()
        self._d: dict[tuple[str, str], str] = {}

    def get_password(self, service, username):
        return self._d.get((service, username))

    def set_password(self, service, username, password):
        self._d[(service, username)] = password

    def delete_password(self, service, username):
        self._d.pop((service, username), None)


def _is_loopback(address) -> bool:
    if isinstance(address, tuple):
        host = address[0]
    else:  # AF_UNIX paths etc.
        return True
    if host in ("localhost", ""):
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


@pytest.fixture(autouse=True)
def _isolate(monkeypatch, tmp_path):
    def guard(orig):
        def wrapper(self, address, *a, **kw):
            if not _is_loopback(address):
                raise RuntimeError("network blocked in tests")
            return orig(self, address, *a, **kw)

        return wrapper

    monkeypatch.setattr(socket.socket, "connect", guard(socket.socket.connect))
    monkeypatch.setattr(socket.socket, "connect_ex", guard(socket.socket.connect_ex))
    orig_cc = socket.create_connection

    def create_connection(address, *a, **kw):
        if not _is_loopback(address):
            raise RuntimeError("network blocked in tests")
        return orig_cc(address, *a, **kw)

    monkeypatch.setattr(socket, "create_connection", create_connection)

    def no_browser(*a, **kw):
        raise RuntimeError("browser blocked in tests")

    monkeypatch.setattr(webbrowser, "open", no_browser)

    class Blocked(webbrowser.BaseBrowser):  # jbench launches via webbrowser.get().open()
        def open(self, *a, **kw):
            raise RuntimeError("browser blocked in tests")

    monkeypatch.setattr(webbrowser, "get", lambda *a, **kw: Blocked("blocked"))

    keyring.set_keyring(MemoryKeyring())

    for name in ("config", "cache", "data"):
        d = tmp_path / name
        monkeypatch.setattr(
            platformdirs,
            f"user_{name}_dir",
            lambda *a, _d=d, **kw: str(_d),
        )

    for k in [k for k in os.environ if k.startswith("JBENCH_")]:
        monkeypatch.delenv(k)
