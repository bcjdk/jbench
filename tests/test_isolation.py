import httpx
import keyring
import platformdirs
import pytest


def test_network_blocked():
    with pytest.raises(Exception) as ei:
        httpx.get("https://example.atlassian.net")
    assert "network blocked" in repr(ei.value) or "network blocked" in repr(ei.value.__cause__)


def test_keyring_isolated():
    assert keyring.get_password("jbench", "x") is None
    keyring.set_password("jbench", "x", "v")
    assert keyring.get_password("jbench", "x") == "v"


def test_platformdirs_redirected(tmp_path):
    assert platformdirs.user_config_dir("jbench").startswith(str(tmp_path))


def test_webbrowser_blocked_in_tests():
    import webbrowser
    with pytest.raises(RuntimeError, match="browser blocked in tests"):
        webbrowser.open("https://example.atlassian.net/browse/DEMO-1")
