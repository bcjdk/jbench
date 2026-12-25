"""Task 3: pin, unpin and alias CLI commands."""
import json

from jbench.cli.main import main
from jbench.config import ProjectPrefs, config_path, load_config, save_config
from jbench.context import AppContext
from jbench.errors import ExitCode, JbenchError
from jbench.jira.fake import FakeJira
from tests.helpers import DEMO, ME, mk
from tests.services.test_destination import OPS, STD, WEB
from tests.test_config import make

SHADOW = ('project OPS now exists; alias "ops" (→ WEB) is ignored — '
          'remove it with jbench alias --remove ops')


def world(**prefs):
    fake = FakeJira([mk(1, assignee=ME)], [DEMO, OPS, WEB],
                    issue_types={p.key: list(STD) for p in (DEMO, OPS, WEB)})
    conf = make(projects=ProjectPrefs(**prefs))
    save_config(conf)
    return fake, lambda: AppContext.for_tests(fake, config=load_config())


def test_pin_json_is_exactly_pins_and_aliases(capsys):
    _fake, make_ctx = world(pins=["OPS"], aliases={"front": "WEB"})
    assert main(["pin", "--json"], make_ctx) == 0
    out = json.loads(capsys.readouterr().out)
    assert out == {"pins": ["OPS"], "aliases": {"front": "WEB"}}
    assert list(out) == ["pins", "aliases"]


def test_pin_unpin_alias_json_shapes(capsys):
    _fake, make_ctx = world()
    assert main(["pin", "OPS", "--json"], make_ctx) == 0
    out = json.loads(capsys.readouterr().out)
    assert out == {"pins": ["OPS"], "aliases": {}} and list(out) == ["pins", "aliases"]
    assert main(["alias", "front", "WEB", "--json"], make_ctx) == 0
    out = json.loads(capsys.readouterr().out)
    assert out == {"pins": ["OPS"], "aliases": {"front": "WEB"}}
    assert list(out) == ["pins", "aliases"]
    assert main(["unpin", "ops", "--json"], make_ctx) == 0
    out = json.loads(capsys.readouterr().out)
    assert out == {"pins": [], "aliases": {"front": "WEB"}}
    assert list(out) == ["pins", "aliases"]
    assert main(["alias", "--remove", "front", "--json"], make_ctx) == 0
    out = json.loads(capsys.readouterr().out)
    assert out == {"pins": [], "aliases": {}} and list(out) == ["pins", "aliases"]


def test_alias_then_add_uses_it(capsys):
    fake, make_ctx = world()
    assert main(["alias", "front", "WEB"], make_ctx) == 0
    capsys.readouterr()
    assert load_config().projects.aliases == {"front": "WEB"}
    assert main(["add", "-p", "front", "X", "--json"], make_ctx) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["project"] == "WEB" and out["key"] == "WEB-1"
    created = [c for c in fake.calls if c[0] == "create_issue"]
    assert created and created[0][1]["project"]["key"] == "WEB"


def test_unpin_and_alias_remove_work_offline(capsys):
    _fake, _ = world(pins=["OPS"], aliases={"front": "WEB"})
    # No token anywhere: any adapter() call would fail with exit 4.
    make_offline = lambda: AppContext(config_loader=load_config, env={})
    assert main(["unpin", "ops"], make_offline) == 0
    capsys.readouterr()
    assert load_config().projects.pins == []
    assert main(["alias", "--remove", "FRONT"], make_offline) == 0
    capsys.readouterr()
    assert load_config().projects.aliases == {}


def _blocked(fake, message="the token belongs to another account"):
    def make():
        ctx = AppContext.for_tests(fake, config=load_config())
        ctx.identity_blocked = message
        return ctx
    return make


def test_blocked_identity_refuses_remote_commands_exit_4(capsys):
    fake, _ = world(pins=["OPS"], aliases={"front": "WEB"})
    before = config_path().read_bytes()
    make_ctx = _blocked(fake)
    for argv in (["pin", "WEB"], ["alias", "back", "WEB"], ["unpin", "WEB"]):
        assert main(argv, make_ctx) == 4
        cap = capsys.readouterr()
        assert cap.out == "" and "the token belongs to another account" in cap.err
    assert fake.calls == []
    assert config_path().read_bytes() == before


def test_blocked_identity_allows_listing_and_local_removal(capsys):
    fake, _ = world(pins=["OPS"], aliases={"front": "WEB"})
    make_ctx = _blocked(fake)
    assert main(["pin"], make_ctx) == 0
    assert "OPS" in capsys.readouterr().out
    assert main(["alias"], make_ctx) == 0
    assert "front → WEB" in capsys.readouterr().out
    assert main(["unpin", "ops"], make_ctx) == 0
    capsys.readouterr()
    assert load_config().projects.pins == []
    assert main(["alias", "--remove", "front"], make_ctx) == 0
    capsys.readouterr()
    assert load_config().projects.aliases == {}
    assert fake.calls == []


def test_human_output_and_notes_on_stderr(capsys):
    _fake, make_ctx = world(pins=["OPS"], aliases={"front": "WEB"})
    assert main(["pin", "OPS"], make_ctx) == 0
    cap = capsys.readouterr()
    assert cap.out.splitlines() == ["pinned: OPS", "front → WEB"]
    assert "OPS is already pinned" in cap.err

    assert main(["alias", "front", "OPS"], make_ctx) == 0
    cap = capsys.readouterr()
    assert cap.out.splitlines() == ["pinned: OPS", "front → OPS"]
    assert "front now points to OPS (was WEB)" in cap.err

    assert main(["alias", "--remove", "x"], make_ctx) == 0
    cap = capsys.readouterr()
    assert cap.out.splitlines() == ["pinned: OPS", "front → OPS"]
    assert 'no alias "x"' in cap.err


def test_human_output_confirms_changes(capsys):
    _fake, make_ctx = world()
    assert main(["pin", "OPS"], make_ctx) == 0
    assert capsys.readouterr().out.splitlines() == [
        "Pinned OPS", "pinned: OPS", "no aliases"]
    assert main(["alias", "front", "WEB"], make_ctx) == 0
    assert capsys.readouterr().out.splitlines() == [
        "pinned: OPS", "front → WEB"]
    assert main(["unpin", "ops"], make_ctx) == 0
    assert capsys.readouterr().out.splitlines() == [
        "Unpinned OPS", "no pins", "front → WEB"]
    assert main(["alias", "--remove", "front"], make_ctx) == 0
    assert capsys.readouterr().out.splitlines() == [
        "Removed alias front", "no pins", "no aliases"]


def test_confirmation_is_sanitized(capsys):
    from jbench.cli.render import render
    from jbench.results import ProjectPrefsResult
    out = render(ProjectPrefsResult(pins=["OPS"], aliases={},
                                    confirmation="Pinned \x1b[31mOPS"),
                 "human", None, False)
    assert out.splitlines() == ["Pinned [31mOPS", "pinned: OPS", "no aliases"]


def test_empty_human_lists(capsys):
    _fake, make_ctx = world()
    assert main(["pin"], make_ctx) == 0
    assert capsys.readouterr().out.splitlines() == ["no pins", "no aliases"]
    assert main(["alias"], make_ctx) == 0
    assert capsys.readouterr().out.splitlines() == ["no pins", "no aliases"]


def test_shadow_warning_on_stderr_only(capsys):
    _fake, make_ctx = world(aliases={"ops": "WEB"})
    assert main(["pin", "ops", "--json"], make_ctx) == 0
    cap = capsys.readouterr()
    assert json.loads(cap.out) == {"pins": ["OPS"], "aliases": {"ops": "WEB"}}
    assert "now exists" not in cap.out and "ignored" not in cap.out
    assert f"warning: {SHADOW}" in cap.err


def test_unknown_project_pin_and_alias_exit_6(capsys):
    _fake, make_ctx = world()
    assert main(["pin", "NOPE"], make_ctx) == 6
    assert main(["alias", "front", "NOPE"], make_ctx) == 6
    cap = capsys.readouterr()
    assert cap.out == ""
    assert load_config().projects == ProjectPrefs()


def test_alias_unknown_and_remove_unknown_exit_codes(capsys):
    _fake, make_ctx = world()
    assert main(["alias", "demo-1", "OPS"], make_ctx) == 2
    assert "issue key" in capsys.readouterr().err
    assert main(["alias", "ops", "WEB"], make_ctx) == 2
    assert '"ops" is a project key; aliases cannot shadow project keys' in capsys.readouterr().err
    assert main(["alias", "web", "WEB"], make_ctx) == 2
    assert '"web" is a project key; aliases cannot shadow project keys' in capsys.readouterr().err
    assert main(["alias", "--remove", "x"], make_ctx) == 0
    assert 'no alias "x"' in capsys.readouterr().err
    assert load_config().projects.aliases == {}


def test_alias_inaccessible_project_key_name_exit_2(capsys):
    fake, _ = world()
    real = fake.get_project

    async def get(key):
        if key == "OPS":
            raise JbenchError(ExitCode.PERMISSION, "permission", "no")
        return await real(key)
    fake.get_project = get
    make_ctx = lambda: AppContext.for_tests(fake, config=load_config())
    assert main(["alias", "ops", "WEB"], make_ctx) == 2
    assert '"ops" is a project key; aliases cannot shadow project keys' in capsys.readouterr().err
    assert load_config().projects.aliases == {}


def test_bad_alias_combinations_exit_2(capsys):
    _fake, make_ctx = world()
    for argv in (["alias", "front"], ["alias", "--remove"], ["alias", "--remove", "front", "WEB"]):
        assert main(argv, make_ctx) == 2
        capsys.readouterr()
    assert load_config().projects.aliases == {}


def test_config_changed_exit_2(capsys):
    fake = FakeJira([], [DEMO, OPS])
    conf = make()
    make_ctx = lambda: AppContext.for_tests(fake, config=conf)  # nothing on disk
    assert main(["pin", "OPS", "--json"], make_ctx) == 2
    err = json.loads(capsys.readouterr().err)["error"]
    assert err["category"] == "config_changed"
    assert err["message"] == ("the configuration changed on disk; nothing saved — "
                              "run the command again")


def test_new_commands_have_help(capsys):
    for name in ("pin", "unpin", "alias"):
        assert main(["help", name]) == 0
        assert "Usage:" in capsys.readouterr().out


def test_unpin_with_a_missing_config_exits_2(capsys):
    _fake, make_ctx = world(pins=["OPS"])
    ctx = make_ctx()
    config_path().unlink()
    assert main(["unpin", "WEB"], lambda: ctx) == 2
    assert "configuration changed on disk" in capsys.readouterr().err


def test_unpin_unknown_project_nothing_pinned_exits_0(capsys):
    _fake, make_ctx = world()
    assert main(["unpin", "NOPE"], make_ctx) == 0
    cap = capsys.readouterr()
    assert "NOPE is not pinned" in cap.err + cap.out
