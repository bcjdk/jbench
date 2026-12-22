"""Click is confined to parsing: nothing here writes to stdout/stderr."""
import functools
import shlex
from dataclasses import dataclass
from typing import Literal

import click

from ..errors import ExitCode, JbenchError
from ..requests import (
    AddRequest,
    AliasRequest,
    CacheClearRequest,
    CommandRequest,
    ContextRequest,
    DoctorRequest,
    FieldsRequest,
    HistoryClearRequest,
    InitRequest,
    ListRequest,
    LogClearRequest,
    LogoutRequest,
    LogPendingRequest,
    LogRequest,
    ModeRequest,
    OpenRequest,
    PinRequest,
    ProjectsRequest,
    QuitRequest,
    ReconcileRequest,
    RefreshRequest,
    SearchRequest,
    ShowRequest,
    StatusRequest,
    SubRequest,
    UnpinRequest,
    VersionRequest,
)
from ..results import HelpText


@dataclass
class Parsed:
    request: CommandRequest | None = None
    help: HelpText | None = None
    output: Literal["human", "json", "csv"] = "human"
    links: str | None = None
    no_input: bool = False


class _Early(Exception):
    """Raised by eager options to short-circuit parsing with a result."""

    def __init__(self, parsed: Parsed):
        self.parsed = parsed


def _help_cb(ctx: click.Context, param, value):
    if value and not ctx.resilient_parsing:
        raise _Early(Parsed(help=HelpText(text=ctx.get_help())))


def _version_cb(ctx: click.Context, param, value):
    if value and not ctx.resilient_parsing:
        raise _Early(Parsed(request=VersionRequest()))


def _help_option(f):
    return click.option("--help", is_flag=True, is_eager=True, expose_value=False,
                        callback=_help_cb, help="Show this message.")(f)


def common_options(read: bool = False, csv: bool = True):
    def deco(f):
        @functools.wraps(f)
        def wrapper(links, no_input, output=None, **kw):
            return Parsed(request=f(**kw), output=output or "human", links=links,
                          no_input=no_input)

        wrapper = click.option("--no-input", is_flag=True, help="Never prompt.")(wrapper)
        wrapper = click.option("--links", type=click.Choice(["auto", "always", "never"]),
                               help="Hyperlink output mode.")(wrapper)
        if read:
            if csv:
                wrapper = click.option("--csv", "output", flag_value="csv")(wrapper)
            wrapper = click.option("--json", "output", flag_value="json")(wrapper)
        return _help_option(wrapper)

    return deco


@click.group(context_settings={"help_option_names": []}, invoke_without_command=True)
@click.option("--version", is_flag=True, is_eager=True, expose_value=False,
              callback=_version_cb, help="Show version.")
@_help_option
@click.pass_context
def cli(ctx):
    """jbench: personal work management backed by Jira."""
    if ctx.invoked_subcommand is None:
        raise _Early(Parsed(help=HelpText(text=ctx.get_help())))


@cli.command(context_settings={"help_option_names": []})
@click.argument("command", required=False)
@_help_option
@click.pass_context
def help(ctx, command):
    """Show help for a command."""
    target = ctx.parent.command.get_command(ctx.parent, command) if command else None
    if command and target is None:
        raise click.UsageError(f"No such command '{command}'.")
    sub = click.Context(target, info_name=command, parent=ctx.parent) if target else ctx.parent
    raise _Early(Parsed(help=HelpText(text=sub.get_help())))


@cli.command(context_settings={"help_option_names": []})
@click.argument("key")
@common_options(read=True)
def show(key):
    """Show one issue."""
    return ShowRequest(key=key)


@cli.command(name="list", context_settings={"help_option_names": []})
@click.option("--created", is_flag=True, help="Issues you created, not assigned to you.")
@click.option("-p", "--project", "projects", multiple=True, help="Limit to a project (key or exact name).")
@common_options(read=True)
def list_(created, projects):
    """List your cross-project workload."""
    return ListRequest(created=created, projects=list(projects))


@cli.command(context_settings={"help_option_names": []})
@click.argument("text")
@common_options(read=True)
def search(text):
    """Search issue text across projects."""
    return SearchRequest(text=text)


@cli.command(name="projects", context_settings={"help_option_names": []})
@click.option("--all", "all_", is_flag=True, help="All accessible projects.")
@common_options(read=True)
def projects_(all_):
    """List relevant projects."""
    return ProjectsRequest(all=all_)


def _create_options(f):
    f = click.option("--field", "fields", multiple=True, metavar="NAME=VALUE",
                     help="Set a field (repeatable): a field name or id; options by name or id:<id>.")(f)
    f = click.option("--new-despite-unknown", metavar="OP",
                     help="Create even though operation OP (same task) has an unknown outcome.")(f)
    f = click.option("--assignee", type=click.Choice(["me", "default", "none"]), default="me",
                     help="me (default), the project's default assignee, or unassigned.")(f)
    return click.option("--type", "type_", metavar="TYPE", help="Issue type name.")(f)


@cli.command(context_settings={"help_option_names": []})
@click.option("-p", "--project", help="Project key or exact name (overrides the working context).")
@_create_options
@click.argument("summary")
@common_options(read=True, csv=False)
def add(project, type_, assignee, new_despite_unknown, fields, summary):
    """Create a task."""
    return AddRequest(summary=summary, project=project, type=type_, assignee=assignee,
                      new_despite_unknown=new_despite_unknown, fields=list(fields))


@cli.command(name="sub", context_settings={"help_option_names": []})
@_create_options
@click.argument("parent")
@click.argument("summary")
@common_options(read=True, csv=False)
def sub_(type_, assignee, new_despite_unknown, fields, parent, summary):
    """Create a sub-task of PARENT (or a child of an epic)."""
    return SubRequest(parent=parent, summary=summary, type=type_, assignee=assignee,
                      new_despite_unknown=new_despite_unknown, fields=list(fields))


@cli.command(context_settings={"help_option_names": []})
@click.option("-p", "--project", help="Project key or exact name (overrides the working context).")
@click.option("--parent", help="Parent issue key: list the sub-task (or epic child) fields it takes.")
@click.option("--type", "type_", metavar="TYPE", help="Issue type name.")
@common_options(read=True, csv=False)
def fields(project, parent, type_):
    """List the fields --field accepts for a destination."""
    return FieldsRequest(project=project, parent=parent, type=type_)


@cli.command(context_settings={"help_option_names": []})
@click.argument("key")
@click.argument("target", nargs=-1)
@common_options(read=True, csv=False)
def status(key, target):
    """Change an issue's status using Jira's available transitions."""
    return StatusRequest(key=key, target=" ".join(target) if target else None)


@cli.command(context_settings={"help_option_names": []})
@click.argument("key")
@common_options(read=True, csv=False)
def done(key):
    """Move an issue to a Done status."""
    return StatusRequest(key=key, done=True)


@cli.command(name="context", context_settings={"help_option_names": []})
@click.argument("key", required=False)
@click.option("--clear", is_flag=True, help="Forget the working context.")
@common_options(read=True, csv=False)
def context_(key, clear):
    """Show or set where new issues go (the working context): a project key or exact name.

    \b
    Outside the workspace this prints a shell line (POSIX shells):
      eval "$(jbench context KEY)"
    --clear prints `unset JBENCH_CONTEXT`. Inside the workspace it changes
    the session only."""
    return ContextRequest(key=key, clear=clear)


@cli.command(context_settings={"help_option_names": []})
@click.argument("project", required=False)
@common_options(read=True, csv=False)
def pin(project):
    """Pin a project so it comes first when choosing one (no PROJECT: list pins)."""
    return PinRequest(project=project)


@cli.command(context_settings={"help_option_names": []})
@click.argument("project")
@common_options(read=True, csv=False)
def unpin(project):
    """Unpin a project (a stored pin key works offline)."""
    return UnpinRequest(project=project)


@cli.command(name="alias", context_settings={"help_option_names": []})
@click.argument("name", required=False)
@click.argument("project", required=False)
@click.option("--remove", is_flag=True, help="Remove an alias.")
@common_options(read=True, csv=False)
def alias_(name, project, remove):
    """Give a project a short alias NAME for PROJECT (no arguments: list aliases)."""
    return AliasRequest(name=name, project=project, remove=remove)


@cli.command(name="open", context_settings={"help_option_names": []})
@click.argument("ref")
@common_options()
def open_(ref):
    """Open an issue, or a project by key or exact name, in the browser."""
    return OpenRequest(ref=ref)


@cli.group(name="log", invoke_without_command=True, context_settings={"help_option_names": []})
@click.option("--limit", type=click.IntRange(min=1), default=50, help="Number of lines.")
@common_options(read=True, csv=False)
def log_(limit):
    """Show the action log (Jira writes and identity events)."""
    return LogRequest(limit=limit)


@log_.command(name="clear", context_settings={"help_option_names": []})
@click.option("--force", is_flag=True, help="Clear even with unresolved operations.")
@common_options()
def log_clear(force):
    """Clear the action log."""
    return LogClearRequest(force=force)


@log_.command(name="pending", context_settings={"help_option_names": []})
@common_options(read=True, csv=False)
def log_pending():
    """List operations whose outcome is unknown."""
    return LogPendingRequest()


@cli.command(context_settings={"help_option_names": []})
@click.argument("op")
@common_options(read=True, csv=False)
def reconcile(op):
    """Find out what happened to an operation with an unknown outcome."""
    return ReconcileRequest(op=op)


@cli.group(name="cache", context_settings={"help_option_names": []})
@_help_option
def cache_():
    """Manage the local snapshot cache."""


@cache_.command(name="clear", context_settings={"help_option_names": []})
@common_options()
def cache_clear():
    """Delete the cached board snapshot for this account."""
    return CacheClearRequest()


@cli.group(name="history", context_settings={"help_option_names": []})
@_help_option
def history_():
    """Manage the console command history."""


@history_.command(name="clear", context_settings={"help_option_names": []})
@common_options()
def history_clear():
    """Delete the console command history for this account."""
    return HistoryClearRequest()


@cli.command(context_settings={"help_option_names": []})
@click.option("--site", help="Jira Cloud site, e.g. https://<name>.atlassian.net.")
@click.option("--email", help="Atlassian account email.")
@click.option("--token-env", help="Read the API token from this environment variable "
              "(not stored in the keychain).")
@click.option("--scoped/--classic", default=None, help="API token type.")
@click.option("--yes", is_flag=True, help="Replace an existing configuration without asking.")
@click.option("--import-jira-cli", is_flag=True,
              help="Take site and login (only) from a jira-cli config.")
@common_options()
def init(site, email, token_env, scoped, yes, import_jira_cli):
    """Set up jbench for a Jira Cloud site (verifies before saving)."""
    return InitRequest(site=site, email=email, token_env=token_env, scoped=scoped, yes=yes,
                       import_jira_cli=import_jira_cli)


@cli.command(context_settings={"help_option_names": []})
@click.option("--purge", is_flag=True,
              help="Also delete the config, saved board, console history and action log.")
@click.option("--force", is_flag=True, help="With --purge: delete even with unresolved operations.")
@click.option("--yes", is_flag=True, help="With --purge: don't ask for confirmation.")
@common_options()
def logout(purge, force, yes):
    """Remove the stored API token (--purge: all local jbench data)."""
    if (force or yes) and not purge:
        raise click.UsageError("--force and --yes only apply with --purge")
    return LogoutRequest(purge=purge, force=force, yes=yes)


@cli.command(context_settings={"help_option_names": []})
@common_options(read=True, csv=False)
def doctor():
    """Check configuration, token, connectivity and identity."""
    return DoctorRequest()


@cli.command(context_settings={"help_option_names": []})
@common_options()
def refresh():
    """Refresh the board now (workspace only)."""
    return RefreshRequest()


@cli.command(name="mode", context_settings={"help_option_names": []})
@click.argument("mode", type=click.Choice(["split", "board", "console"]))
@common_options()
def mode_(mode):
    """Switch the workspace layout (workspace only)."""
    return ModeRequest(mode=mode)


@cli.command(name="quit", context_settings={"help_option_names": []})
@common_options()
def quit_():
    """Leave the workspace (workspace only)."""
    return QuitRequest()


def check_scope(request: CommandRequest, where: Literal["standalone", "workspace"]) -> None:
    """Reject a command that cannot run here, before it can reach any handler."""
    if request.scope in ("any", where):
        return
    cmd = cli_name(request)
    if where == "standalone":
        raise JbenchError(ExitCode.USAGE, "workspace_only",
                          f"`{cmd}` only works inside the jbench workspace")
    raise JbenchError(ExitCode.USAGE, "standalone_only",
                      f"`{cmd}` only works outside the workspace — run `jbench {cmd}` in a shell")


def cli_name(request: CommandRequest) -> str:
    return type(request).__name__.removesuffix("Request").lower()


def parse_line(args: list[str]) -> Parsed:
    try:
        # standalone_mode=False: click raises instead of echoing/exiting.
        result = cli.main(args=list(args), prog_name="jbench", standalone_mode=False)
    except _Early as e:
        return e.parsed
    except click.exceptions.Exit:
        return Parsed(help=HelpText(text=""))
    except click.ClickException as e:
        raise JbenchError(ExitCode.USAGE, "usage", e.format_message()) from None
    except click.Abort:
        raise JbenchError(ExitCode.USAGE, "usage", "aborted") from None
    assert isinstance(result, Parsed)
    return result


def wants_json(args: list[str]) -> bool:
    return "--json" in args


def split_line(line: str) -> list[str]:
    try:
        return shlex.split(line)
    except ValueError:
        raise JbenchError(ExitCode.USAGE, "usage", "unbalanced quotes") from None
