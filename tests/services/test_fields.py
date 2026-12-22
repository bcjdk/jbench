import pytest

from jbench.models import AllowedValue, FieldMeta
from jbench.services.fields import FieldSpec, classify, serialize


def fm(fid, name, schema_type, **kw):
    kw.setdefault("required", True)
    kw.setdefault("has_default", False)
    return FieldMeta(field_id=fid, name=name, schema_type=schema_type, **kw)


OPTS = [AllowedValue(id="1", name="Red"), AllowedValue(id="2", name="Blue")]


def spec(kind, name="Due date", options=()):
    return FieldSpec(field_id="f", name=name, kind=kind, required=True, options=list(options))


def test_classify_mixed_fixture():
    fields = [
        fm("summary", "Summary", "string", system="summary"),
        fm("issuetype", "Issue Type", "issuetype"),
        fm("duedate", "Due date", "date", system="duedate"),
        fm("customfield_1", "Notes", "string",
           custom="com.atlassian.jira.plugin.system.customfieldtypes:textarea"),
        fm("description", "Description", "string", system="description"),
        fm("customfield_2", "Team", "option", allowed_values=OPTS),
        fm("customfield_3", "Empty select", "option"),
        fm("customfield_4", "Owner", "user"),
        fm("customfield_5", "Defaulted", "string", has_default=True),
        fm("customfield_6", "Optional", "string", required=False),
        fm("labels", "Labels", "array", items="string", system="labels"),
        fm("customfield_7", "Tags", "array", items="string"),
        fm("components", "Components", "array", items="component", allowed_values=OPTS),
    ]
    specs, unsupported = classify(fields)
    assert {s.field_id: s.kind for s in specs} == {
        "duedate": "date", "customfield_1": "textarea", "description": "textarea",
        "customfield_2": "option", "labels": "labels", "components": "multi_option"}
    assert [f.field_id for f in unsupported] == ["customfield_3", "customfield_4", "customfield_7"]


def test_serialize_table():
    assert serialize(spec("text"), "hi") == "hi"
    assert serialize(spec("number"), "3") == 3
    assert serialize(spec("number"), "2.5") == 2.5
    assert serialize(spec("date"), "2026-01-31") == "2026-01-31"
    assert serialize(spec("datetime"), "2026-12-15T10:30+01:00") == "2026-12-15T10:30:00.000+0100"
    assert serialize(spec("datetime"), "2026-12-15T10:30:00Z") == "2026-12-15T10:30:00.000+0000"
    assert serialize(spec("option", options=OPTS), "2") == {"id": "2"}
    assert serialize(spec("multi_option", options=OPTS), ["1", "2"]) == [{"id": "1"}, {"id": "2"}]
    assert serialize(spec("multi_option", options=OPTS), ["2", "1", "2"]) == [{"id": "2"}, {"id": "1"}]
    assert serialize(spec("labels"), "a, b") == ["a", "b"]
    assert serialize(spec("textarea"), "x") == {"type": "doc", "version": 1, "content": [
        {"type": "paragraph", "content": [{"type": "text", "text": "x"}]}]}


@pytest.mark.parametrize("kind,raw,msg", [
    ("date", "31/01/2026", "Due date: use YYYY-MM-DD"),
    ("date", "20260131", "Due date: use YYYY-MM-DD"),
    ("datetime", "2026-01-31T10:00:00", "Due date: use ISO-8601 with a UTC offset, e.g. 2026-01-31T10:00+01:00"),
    ("number", "abc", "Due date: not a number"),
    ("number", "nan", "Due date: not a number"),
    ("text", "  ", "Due date: required"),
    ("labels", "a b, c", "Due date: labels cannot contain spaces"),
    ("option", "9", "Due date: choose one of the listed options"),
])
def test_serialize_errors(kind, raw, msg):
    with pytest.raises(ValueError) as e:
        serialize(spec(kind, options=OPTS), raw)
    assert str(e.value) == msg


def test_classify_without_skip_flags_assignee_unsupported():
    fields = [
        fm("assignee", "Assignee", "user", system="assignee"),
        fm("reporter", "Reporter", "user", system="reporter"),
    ]
    assert classify(fields) == ([], [])
    specs, unsupported = classify(fields, skip=frozenset())
    assert specs == []
    assert [f.field_id for f in unsupported] == ["assignee", "reporter"]


def test_error_message_sanitizes_field_name():
    with pytest.raises(ValueError) as e:
        serialize(spec("date", name="Due\x1b]8;;http://x\x07"), "bad")
    assert "\x1b" not in str(e.value) and "\x07" not in str(e.value)
