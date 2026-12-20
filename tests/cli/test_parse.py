import pytest

from jbench.cli.commands import parse_line, split_line, wants_json
from jbench.errors import ExitCode, JbenchError
from jbench.requests import ShowRequest, VersionRequest


def test_parse_show():
    p = parse_line(["show", "DEMO-1"])
    assert p.request == ShowRequest(key="DEMO-1")
    assert p.output == "human" and p.links is None and not p.no_input


def test_parse_options_after_subcommand():
    p = parse_line(["show", "DEMO-1", "--no-input", "--links", "never", "--json"])
    assert p.no_input and p.links == "never" and p.output == "json"


@pytest.mark.parametrize("args", [[], ["--help"], ["help"], ["show", "--help"], ["help", "show"]])
def test_parse_help_no_output(args, capsys):
    p = parse_line(args)
    assert p.request is None and "Usage" in p.help.text
    out = capsys.readouterr()
    assert out.out == "" and out.err == ""


def _command_paths(group, prefix=()):
    for name, cmd in group.commands.items():
        yield (*prefix, name)
        if hasattr(cmd, "commands"):
            yield from _command_paths(cmd, (*prefix, name))


def test_every_command_and_group_accepts_help(capsys):
    from jbench.cli.commands import cli
    paths = list(_command_paths(cli))
    assert ("cache",) in paths and ("history", "clear") in paths
    for path in paths:
        p = parse_line([*path, "--help"])
        assert p.request is None and "Usage" in p.help.text, path
    out = capsys.readouterr()
    assert out.out == "" and out.err == ""


def test_parse_version():
    assert parse_line(["--version"]).request == VersionRequest()


@pytest.mark.parametrize("args", [["show"], ["nope"], ["show", "A-1", "--bogus"],
                                  ["show", "A-1", "--links", "x"]])
def test_parse_usage_error(args, capsys):
    with pytest.raises(JbenchError) as e:
        parse_line(args)
    assert e.value.code == ExitCode.USAGE and e.value.category == "usage"
    out = capsys.readouterr()
    assert out.out == "" and out.err == ""


def test_split_line_unbalanced_quote():
    with pytest.raises(JbenchError) as e:
        split_line('add "oops')
    assert e.value.code == ExitCode.USAGE and "unbalanced" in e.value.message
    assert split_line('show "A-1"') == ["show", "A-1"]


def test_wants_json():
    assert wants_json(["show", "--json"]) and not wants_json(["show"])
