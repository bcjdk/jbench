"""Task 6: read-only `fields` command lists what --field accepts for a destination."""
import json

from rich.text import Text

from jbench.cli.main import main
from jbench.cli.render import render
from jbench.config import ProjectPrefs, load_config, save_config
from jbench.context import AppContext
from jbench.jira.fake import FakeJira
from jbench.models import AllowedValue, FieldMeta, IssueTypeMeta
from jbench.requests import FieldsRequest
from jbench.results import FieldList
from jbench.services.capture import list_fields
from jbench.services.fields import FieldSpec
from jbench.tui.rich_render import render_rich
from tests.cli.test_read_commands import CFG, mkctx
from tests.helpers import DEMO, ScriptedUi
from tests.services.test_destination import OPS, STD, SUB, TASK, hier


def fm(fid, name, schema_type="string", required=False, **kw):
    kw.setdefault("has_default", False)
    return FieldMeta(field_id=fid, name=name, schema_type=schema_type, required=required, **kw)


def av(*pairs):
    return [AllowedValue(id=i, name=n) for i, n in pairs]


SUMMARY = fm("summary", "Summary", required=True, system="summary")
DESCRIPTION = fm("description", "Description", system="description")
PRIORITY = fm("priority", "Priority", "priority", required=True, has_default=True,
              allowed_values=av(("1", "High"), ("2", "Medium"), ("3", "Low")))
REGION = fm("customfield_10010", "Region", "option",
            allowed_values=av(("1", "North, South"), ("2", "1")))
LABELS = fm("labels", "Labels", "array", items="string", system="labels")
TEAMS = fm("customfield_10030", "Teams", "array", items="option",
           allowed_values=av(("1", "Red"), ("2", "Blue")))
DUEDATE = fm("duedate", "Due date", "date")
APPROVER = fm("customfield_10020", "Approver", "user")

TASK_FIELDS = [SUMMARY, DESCRIPTION, PRIORITY, REGION, LABELS, TEAMS, DUEDATE, APPROVER]
SUB_FIELDS = [DESCRIPTION, PRIORITY, REGION]
OPS_FIELDS = [DESCRIPTION, PRIORITY, REGION, LABELS, TEAMS,
              fm("duedate", "Due date", "date", required=True),
              fm("customfield_10020", "Approver", "user", required=True)]


def fake():
    return FakeJira(
        [hier(1, 0)], [DEMO, OPS],
        issue_types={"DEMO": list(STD), "OPS": list(STD)},
        fields={("DEMO", TASK.id): TASK_FIELDS, ("DEMO", SUB.id): SUB_FIELDS,
                ("OPS", TASK.id): OPS_FIELDS, ("OPS", SUB.id): SUB_FIELDS},
    )


def log_path():
    from jbench.config import identity_dir
    return identity_dir("data", CFG.identity) / "actions.log"


def test_fields_json_exact_keys_and_priority_offered(capsys):
    assert main(["fields", "-p", "DEMO", "--json"], mkctx(fake())) == 0
    out = json.loads(capsys.readouterr().out)
    assert list(out) == ["project", "type", "parent", "fields"]
    assert (out["project"], out["type"], out["parent"]) == ("DEMO", "Task", None)
    assert [f["id"] for f in out["fields"]] == [
        "description", "priority", "customfield_10010", "labels", "customfield_10030", "duedate"]
    assert all(list(f) == ["id", "name", "kind", "required", "options"] for f in out["fields"])
    assert out["fields"][1] == {
        "id": "priority", "name": "Priority", "kind": "option", "required": False,
        "options": [{"id": "1", "name": "High"}, {"id": "2", "name": "Medium"},
                    {"id": "3", "name": "Low"}]}
    assert all(not f["required"] for f in out["fields"])  # Priority has a default: optional


def test_fields_parent_lists_subtask_type_fields(capsys):
    assert main(["fields", "--parent", "DEMO-1", "--json"], mkctx(fake())) == 0
    out = json.loads(capsys.readouterr().out)
    assert (out["project"], out["type"], out["parent"]) == ("DEMO", "Sub-task", "DEMO-1")
    assert [f["id"] for f in out["fields"]] == ["description", "priority", "customfield_10010"]


def test_fields_project_and_parent_exclusive_exit2(capsys):
    f = fake()
    assert main(["fields", "-p", "DEMO", "--parent", "DEMO-1"], mkctx(f)) == 2
    cap = capsys.readouterr()
    assert cap.out == "" and "not both" in cap.err
    assert not [c for c in f.calls if c[0] in ("create_issue", "transition_issue")]


def test_fields_without_destination_non_interactive_exit3(capsys):
    f = fake()
    assert main(["fields"], mkctx(f), stdin_tty=False, stdout_tty=True) == 3
    assert "no destination" in capsys.readouterr().err
    assert not [c for c in f.calls if c[0] in ("create_issue", "transition_issue")]


def test_fields_writes_nothing_to_jira_or_action_log(capsys):
    f = fake()
    assert main(["fields", "-p", "DEMO"], mkctx(f)) == 0
    assert not [c for c in f.calls if c[0] in ("create_issue", "transition_issue")]
    assert not log_path().exists()
    assert not list(log_path().parent.iterdir())  # no action log, not even a lock file


def test_fields_includes_supported_required_in_createmeta_order(capsys):
    assert main(["fields", "-p", "OPS", "--json"], mkctx(fake())) == 0
    out = json.loads(capsys.readouterr().out)
    assert [(f["id"], f["required"]) for f in out["fields"]] == [
        ("description", False), ("priority", False), ("customfield_10010", False),
        ("labels", False), ("customfield_10030", False), ("duedate", True)]
    assert "customfield_10020" not in [f["id"] for f in out["fields"]]  # unsupported required hidden


def test_fields_human_output_options_indented(capsys):
    assert main(["fields", "-p", "DEMO"], mkctx(fake())) == 0
    lines = capsys.readouterr().out.splitlines()
    assert lines[0] == "DEMO · Task"
    assert lines[1] == "Description (description) · textarea"
    assert lines[2] == "Priority (priority) · option"
    assert lines[3:6] == ["  High (id:1)", "  Medium (id:2)", "  Low (id:3)"]
    assert "Region (customfield_10010) · option" in lines
    assert "  North, South (id:1)" in lines and "  1 (id:2)" in lines


def test_fields_human_marks_required_fields_json_unchanged(capsys):
    assert main(["fields", "-p", "OPS"], mkctx(fake())) == 0
    lines = capsys.readouterr().out.splitlines()
    assert lines[0] == "OPS · Task"
    assert "Due date (duedate) · date · required" in lines
    assert "Description (description) · textarea" in lines  # optional: no marker
    assert [ln for ln in lines if ln.endswith("· required")] == ["Due date (duedate) · date · required"]
    assert main(["fields", "-p", "OPS", "--json"], mkctx(fake())) == 0
    out = capsys.readouterr().out
    assert "required\": true" in out and "· required" not in out


def test_fields_human_names_the_parent(capsys):
    assert main(["fields", "--parent", "DEMO-1"], mkctx(fake())) == 0
    assert capsys.readouterr().out.splitlines()[0] == "DEMO · Sub-task under DEMO-1"


def test_fields_shadowed_alias_warns_on_stderr_not_json(capsys):
    cfg = CFG.model_copy(update={"projects": ProjectPrefs(aliases={"ops": "DEMO"})})
    note = ('project OPS now exists; alias "ops" (→ DEMO) is ignored — '
            'remove it with jbench alias --remove ops')
    assert main(["fields", "-p", "ops"], mkctx(fake(), cfg)) == 0
    cap = capsys.readouterr()
    assert cap.out.splitlines()[0] == "OPS · Task"
    assert f"warning: {note}" in cap.err
    assert main(["fields", "-p", "ops", "--json"], mkctx(fake(), cfg)) == 0
    cap = capsys.readouterr()
    assert list(json.loads(cap.out)) == ["project", "type", "parent", "fields"]
    assert note not in cap.out and f"warning: {note}" in cap.err


def test_fields_output_sanitized(capsys):
    evil = "\x1b[31m"
    f = FakeJira([], [DEMO], issue_types={"DEMO": [TASK]},
                 fields={("DEMO", TASK.id): [
                     fm("priority", f"Prior{evil}ity", "priority",
                        allowed_values=av(("1", f"Hi{evil}gh")))]})
    assert main(["fields", "-p", "DEMO"], mkctx(f)) == 0
    out = capsys.readouterr().out
    assert "\x1b" not in out
    assert "Prior[31mity (priority) · option" in out
    assert "  Hi[31mgh (id:1)" in out
    assert main(["fields", "-p", "DEMO", "--json"], mkctx(f)) == 0
    assert "\x1b" not in capsys.readouterr().out


def test_fields_tui_renders_as_text():
    r = FieldList(project="DEMO", type="Task", type_id="10001", parent=None,
                  fields=[FieldSpec(field_id="description", name="Description", kind="textarea",
                                    required=False),
                          FieldSpec(field_id="priority", name="Priority", kind="option",
                                    required=False, options=av(("1", "High")))])
    t = render_rich(r, "example.atlassian.net")
    assert isinstance(t, Text)
    assert t.plain == render(r, "human", "example.atlassian.net", links=False)
    assert t.plain.splitlines() == [
        "DEMO · Task", "Description (description) · textarea", "Priority (priority) · option",
        "  High (id:1)"]


def test_fields_help_mentions_options(capsys):
    assert main(["help", "fields"]) == 0
    out = capsys.readouterr().out
    assert "Usage:" in out and "List" in out
    for opt in ("-p", "--project", "--parent", "--type", "--json"):
        assert opt in out


async def test_fields_remembers_issue_type_and_caches_createmeta():
    bug = IssueTypeMeta(id="10002", name="Bug", subtask=False, hierarchy_level=0)
    story = IssueTypeMeta(id="10005", name="Story", subtask=False, hierarchy_level=0)
    f = FakeJira([], [DEMO], issue_types={"DEMO": [bug, story]},
                 fields={("DEMO", bug.id): TASK_FIELDS, ("DEMO", story.id): SUB_FIELDS})
    save_config(CFG)
    ctx = AppContext.for_tests(f, config=CFG)
    r = await list_fields(ctx, FieldsRequest(project="DEMO"), ScriptedUi(choices=[1]))
    assert (r.project, r.type, r.type_id) == ("DEMO", "Story", story.id)
    assert [s.field_id for s in r.fields] == ["description", "priority", "customfield_10010"]
    assert load_config().capture.issue_types == {"DEMO": story.id}
    r2 = await list_fields(ctx, FieldsRequest(project="DEMO"), ScriptedUi())
    assert r2.type == "Story"
    assert len([c for c in f.calls if c[0] == "create_fields"]) == 1
