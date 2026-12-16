import json

from jbench.cli.main import main
from jbench.config import Config, load_config, save_config
from jbench.context import AppContext
from jbench.errors import ExitCode, JbenchError
from jbench.jira.fake import FakeJira
from tests.helpers import DEMO, ME, fake_browser, mk
from tests.test_config import ACCT, CLOUD

CFG = Config(site_host="example.atlassian.net",
             api_base=f"https://api.atlassian.com/ex/jira/{CLOUD}", token_type="scoped",
             email="user@example.com", cloud_id=CLOUD, account_id=ACCT,
             display_name="Example User")


def mkctx(fake, cfg=CFG, env=None):
    def f():
        ctx = AppContext.for_tests(fake, config=cfg)
        if env is not None:
            ctx.env = env
        return ctx
    return f


def test_cli_list_json_no_escape(capsys):
    f = FakeJira([mk(1, assignee=ME)], [DEMO])
    assert main(["list", "--json", "--links", "always"], mkctx(f), True, True) == 0
    out = capsys.readouterr().out
    assert "\x1b" not in out and json.loads(out)["issues"][0]["key"] == "DEMO-1"


def test_cli_list_partial_exit9(capsys):
    f = FakeJira([mk(n, assignee=ME) for n in range(1, 4)], [DEMO], page_size=2)
    f.fail_on_page(1, JbenchError(ExitCode.NETWORK, "bad_response", "x"))
    assert main(["list"], mkctx(f)) == 9
    assert "DEMO-1" in capsys.readouterr().out


def test_cli_list_auth_failure_exit4(capsys):
    f = FakeJira([mk(n, assignee=ME) for n in range(1, 4)], [DEMO], page_size=2)
    f.fail_on_page(1, JbenchError(ExitCode.AUTH, "auth", "denied"))
    assert main(["list"], mkctx(f)) == 4


def test_cli_list_no_input_flag_never_prompts(capsys):
    f = FakeJira([mk(1, assignee=ME)], [DEMO])
    assert main(["list", "--no-input"], mkctx(f), True, True) == 0


def test_scoped_config_links_use_site(capsys):
    f = FakeJira([mk(1, assignee=ME)], [DEMO])
    assert main(["list", "--links", "always"], mkctx(f)) == 0
    out = capsys.readouterr().out
    assert "https://example.atlassian.net/browse/DEMO-1" in out and "api.atlassian" not in out


def test_done_window_fallback_persisted(monkeypatch, capsys):
    save_config(CFG)  # a save merges into the config file on disk
    saved = []
    monkeypatch.setattr("jbench.config.save_config", lambda c: saved.append(c))
    f = FakeJira([mk(1, assignee=ME)], [DEMO])
    orig = f.search

    async def search(jql, page_token=None, max_results=100):
        if "statusCategoryChangedDate" in jql:
            raise JbenchError(ExitCode.REJECTED, "rejected", "statusCategoryChangedDate bad")
        return await orig(jql, page_token, max_results)

    f.search = search
    assert main(["list"], mkctx(f)) == 0
    assert saved and saved[0].capabilities == {"done_window_field": False}
    cfg2 = CFG.model_copy(update={"capabilities": {"done_window_field": False}})
    f.calls.clear()
    assert main(["list"], mkctx(f, cfg2)) == 0
    assert "resolutiondate" in f.calls[0][1]


def test_search_projects_show_open(monkeypatch, capsys):
    urls = fake_browser(monkeypatch)
    f = FakeJira([mk(1, summary="hello", assignee=ME)], [DEMO])
    assert main(["search", "hello"], mkctx(f)) == 0
    assert main(["projects", "--all"], mkctx(f)) == 0
    assert main(["open", "DEMO-1"], mkctx(f)) == 0
    assert urls == ["https://example.atlassian.net/browse/DEMO-1"]
    assert main(["open", "bad ref"], mkctx(f)) == 6  # a name no project has
    assert main(["open", "bad\nref"], mkctx(f)) == 2


def test_projects_csv_no_escape(capsys):
    f = FakeJira([mk(1, assignee=ME)], [DEMO])
    for argv in (["projects", "--all"], ["projects"]):
        assert main([*argv, "--csv", "--links", "always"], mkctx(f), True, True) == 0
        out = capsys.readouterr().out
        assert "\x1b" not in out
        assert out.splitlines() == ["key,name,url", "DEMO,Demo,https://example.atlassian.net/browse/DEMO"]


def test_projects_csv_formula_guard(capsys):
    f = FakeJira([], [DEMO.model_copy(update={"name": "=HYPERLINK(1)"})])
    assert main(["projects", "--all", "--csv"], mkctx(f)) == 0
    assert "DEMO,'=HYPERLINK(1)," in capsys.readouterr().out


def test_log_csv_is_usage_error(capsys):
    assert main(["log", "--csv"], mkctx(FakeJira([], []))) == 2
    assert "--csv" in capsys.readouterr().err


def test_structured_output_never_links_even_when_forced(monkeypatch, capsys):
    import jbench.cli.main as m
    seen, orig = [], m.render
    monkeypatch.setattr(m, "render", lambda r, o, s, links: seen.append((o, links)) or orig(r, o, s, links))
    f = FakeJira([mk(1, assignee=ME)], [DEMO])
    for out in ("--json", "--csv"):
        assert main(["list", out, "--links", "always"], mkctx(f), True, True) == 0
    assert seen == [("json", False), ("csv", False)]


def _reject_done_window(f):
    orig = f.search

    async def search(jql, page_token=None, max_results=100):
        if "statusCategoryChangedDate" in jql:
            raise JbenchError(ExitCode.REJECTED, "rejected", "statusCategoryChangedDate bad")
        return await orig(jql, page_token, max_results)

    f.search = search


def test_projects_relevant_mode_persists_fallback(monkeypatch, capsys):
    save_config(CFG)  # a save merges into the config file on disk
    saved = []
    monkeypatch.setattr("jbench.config.save_config", lambda c: saved.append(c))
    f = FakeJira([mk(1, assignee=ME)], [DEMO])
    _reject_done_window(f)
    assert main(["projects"], mkctx(f)) == 0
    assert "DEMO" in capsys.readouterr().out
    assert [c.capabilities for c in saved] == [{"done_window_field": False}]
    # the second (created) query already uses the fallback
    assert all("statusCategoryChangedDate" not in c[1] for c in f.calls)


def test_capability_save_failure_still_prints(monkeypatch, capsys):
    save_config(CFG)  # a save merges into the config file on disk
    def fail(c):
        raise OSError("disk full")

    monkeypatch.setattr("jbench.config.save_config", fail)
    f = FakeJira([mk(1, assignee=ME)], [DEMO])
    _reject_done_window(f)
    assert main(["list"], mkctx(f)) == 0
    out = capsys.readouterr()
    assert "DEMO-1" in out.out and out.err.startswith("warning: ")


async def test_capability_fallback_updates_cached_config(monkeypatch):
    from jbench.executor import default_executor
    from jbench.requests import ListRequest
    from jbench.ui import TtyUi
    monkeypatch.setattr("jbench.config.save_config", lambda c: None)
    f = FakeJira([mk(1, assignee=ME)], [DEMO])
    _reject_done_window(f)
    ctx = mkctx(f)()
    await default_executor(ctx).run(ListRequest(), TtyUi(False))
    assert ctx.config_or_none().capabilities == {"done_window_field": False}


def test_capability_save_keeps_external_edits_and_other_accounts(capsys):
    f = FakeJira([mk(1, assignee=ME)], [DEMO])
    _reject_done_window(f)
    save_config(CFG.model_copy(update={"theme": {"failed": "red"}}))  # edited after startup
    assert main(["list"], mkctx(f)) == 0
    disk = load_config()
    assert disk.capabilities == {"done_window_field": False} and disk.theme == {"failed": "red"}
    other = CFG.model_copy(update={"account_id": "557058:00000000-0000-0000-0000-0000000000bb"})
    save_config(other)
    assert main(["list"], mkctx(f)) == 0
    assert load_config() == other  # never written with this account's capability


def test_show_invalid_key_is_usage_before_token(capsys, monkeypatch):
    save_config(CFG)  # config present, NO token anywhere
    monkeypatch.delenv("JBENCH_API_TOKEN", raising=False)
    assert main(["show", "DEMO-1x"], stdin_tty=False, stdout_tty=False) == ExitCode.USAGE
    assert "invalid issue key" in capsys.readouterr().err


def test_show_lowercase_key_is_uppercased(capsys):
    f = FakeJira([mk(1, assignee=ME)], [DEMO])
    assert main(["show", "demo-1"], mkctx(f)) == 0
    assert ("get_issue", "DEMO-1") in f.calls
