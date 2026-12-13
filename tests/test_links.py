import pytest
from rich.cells import cell_len

from jbench.links import (
    fit,
    issue_url,
    links_enabled,
    osc8,
    project_url,
    resolve_link_mode,
    sanitize,
)


def test_sanitize_strips_osc8_injection():
    out = sanitize("a\x1b]8;;https://evil.example\x07b\x1b]8;;\x07c")
    assert "\x1b" not in out and "\x07" not in out


def test_sanitize_bidi_and_separators():
    assert sanitize("a\nb\rc\td e f") == "a b c d e f"
    assert sanitize("a\u202eb\u2066c\u200ed\ufeffe\u061cf\x00g") == "abcdefg"


def test_sanitize_keeps_markup_text():
    assert sanitize("[bold]x[/bold] <b>") == "[bold]x[/bold] <b>"


def test_issue_url_valid():
    assert issue_url("example.atlassian.net", "DEMO-1") == "https://example.atlassian.net/browse/DEMO-1"
    assert project_url("example.atlassian.net", "DEMO") == "https://example.atlassian.net/browse/DEMO"


@pytest.mark.parametrize("key", ["demo-1", "DEMO-", "DEMO-1\n", "DEMO-1/../x", "D-1", "", "DEMO"])
def test_issue_url_invalid_key(key):
    assert issue_url("example.atlassian.net", key) is None


def test_project_url_invalid_key():
    assert project_url("example.atlassian.net", "DEMO-1") is None
    assert project_url("example.atlassian.net", "DEMO\n") is None


@pytest.mark.parametrize("site", ["evil.com", "api.atlassian.com", "example.atlassian.net\n", "a." + "example.atlassian.net", ""])
def test_issue_url_invalid_site(site):
    assert issue_url(site, "DEMO-1") is None
    assert project_url(site, "DEMO") is None


def test_osc8_format():
    assert osc8("https://x", "t") == "\x1b]8;;https://x\x1b\\t\x1b]8;;\x1b\\"


@pytest.mark.parametrize(
    "flag,env,cfg,want",
    [
        ("never", {"JBENCH_LINKS": "always"}, "auto", "never"),
        (None, {"JBENCH_LINKS": "always"}, "never", "always"),
        (None, {}, "never", "never"),
        (None, {}, None, "auto"),
        (None, {"JBENCH_LINKS": "bogus"}, "never", "never"),
        (None, {"JBENCH_LINKS": "bogus"}, "bogus", "auto"),
    ],
)
def test_link_mode_precedence(flag, env, cfg, want):
    assert resolve_link_mode(flag, env, cfg) == want


KITTY = {"TERM": "xterm-kitty", "KITTY_WINDOW_ID": "1"}


@pytest.mark.parametrize(
    "mode,tty,env,want",
    [
        ("always", False, {}, True),
        ("never", True, KITTY, False),
        ("auto", True, KITTY, True),
        ("auto", False, KITTY, False),
        ("auto", True, {**KITTY, "TMUX": "x"}, False),
        ("auto", True, {**KITTY, "STY": "x"}, False),
        ("auto", True, {**KITTY, "TERM": "dumb"}, False),
        ("auto", True, {**KITTY, "TERM": "screen-256color"}, False),
        ("auto", True, {"TERM": "xterm", "WT_SESSION": "g"}, True),
        ("auto", True, {"TERM": "xterm", "TERM_PROGRAM": "iTerm.app"}, True),
        ("auto", True, {"TERM": "xterm", "TERM_PROGRAM": "Apple_Terminal"}, False),
        ("auto", True, {"TERM": "xterm", "VTE_VERSION": "6000"}, True),
        ("auto", True, {"TERM": "xterm", "VTE_VERSION": "4000"}, False),
        ("auto", True, {"TERM": "xterm", "VTE_VERSION": "junk"}, False),
    ],
)
def test_links_enabled(mode, tty, env, want):
    assert links_enabled(mode, tty, env) is want


def test_fit_cjk():
    out = fit("日本語テキスト", 6)
    assert cell_len(out) == 6 and out.endswith("…")


def test_fit_pad_and_exact():
    assert fit("ab", 4) == "ab  "
    assert fit("abcd", 4) == "abcd"
    assert fit("abcde", 4) == "abc…"
    assert fit("x", 0) == ""


def test_issue_url_rejects_non_ascii():
    assert issue_url("example.atlassian.net", "DEMO-١") is None
    assert issue_url("example.atlassian.net", "DÉMO-1") is None
    assert project_url("example.atlassian.net", "DÉMO") is None
    assert issue_url("exämple.atlassian.net", "DEMO-1") is None


@pytest.mark.parametrize(
    "text",
    ["a\x9b31mb", "\x1b]8;;https://evil.example\x1b\\x\x1b]8;;\x1b\\"],
)
def test_sanitize_no_esc_or_c1(text):
    out = sanitize(text)
    assert not any(c == "\x1b" or "\x80" <= c <= "\x9f" for c in out)
