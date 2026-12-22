import pytest

from jbench.errors import ExitCode, JbenchError
from jbench.models import AllowedValue, FieldMeta
from jbench.requests import AddRequest, SubRequest
from jbench.services.field_args import FieldArg, parse_field_args, resolve_field_args
from jbench.services.fields import offerable, serialize


def fm(fid, name, schema_type="string", required=False, **kw):
    kw.setdefault("has_default", False)
    return FieldMeta(field_id=fid, name=name, schema_type=schema_type, required=required, **kw)


def av(*pairs):
    return [AllowedValue(id=i, name=n) for i, n in pairs]


META = [
    fm("summary", "Summary", system="summary", required=True),
    fm("assignee", "Assignee", "user"),
    fm("description", "Description", system="description"),
    fm("priority", "Priority", "priority", required=True, has_default=True,
       allowed_values=av(("1", "High"), ("2", "Medium"), ("3", "Low"))),
    fm("customfield_10010", "Region", "option", allowed_values=av(("1", "North, South"), ("2", "1"))),
    fm("labels", "Labels", "array", items="string", system="labels"),
    fm("customfield_10030", "Teams", "array", items="option",
       allowed_values=av(("1", "Red"), ("2", "Blue"))),
    fm("duedate", "Due date", "date"),
    fm("customfield_10020", "Approver", "user"),
    fm("customfield_10040", "Owner A", "string"),
    fm("customfield_10041", "Owner A", "string"),
]


def resolve(*raw):
    return resolve_field_args(parse_field_args(list(raw)), META)


def fail(*raw, code=ExitCode.USAGE):
    with pytest.raises(JbenchError) as e:
        resolve(*raw)
    assert e.value.code == code
    return e.value


def test_field_arg_splits_on_first_equals():
    assert parse_field_args(["Description=a=b"]) == [FieldArg("Description", "a=b")]
    for bad in ("=x", "Description", "  =x"):
        with pytest.raises(JbenchError) as e:
            parse_field_args([bad])
        assert e.value.code == ExitCode.USAGE


def test_field_by_name_or_id_casefold():
    a = resolve("description=x")[0][0].field_id
    b = resolve("Description=x")[0][0].field_id
    c = resolve("description=x")[0][0].field_id
    assert a == b == c == "description"
    e = fail("owner a=x")
    assert "customfield_10040" in e.message and "customfield_10041" in e.message


def test_unknown_field_lists_offerable():
    e = fail("Nope=x")
    assert "Description" in e.message and "Approver" not in e.message


def test_option_id_prefix_never_a_name():
    assert resolve("Region=id:1")[0][1] == "1"
    assert resolve("Region=1")[0][1] == "2"
    assert serialize(resolve("Region=id:1")[0][0], "1") == {"id": "1"}
    assert resolve("customfield_10010=north, south")[0][1] == "1"


def test_option_unknown_or_ambiguous_exit_2():
    e = fail("Priority=Urgent")
    assert "High (id:1)" in e.message
    fail("Priority=id:9")


def test_jbench_set_field_exit_2_names_option():
    assert "--assignee" in fail("assignee=x").message
    assert "summary" in fail("summary=x").message


def test_unsupported_kind_exit_3():
    e = fail("Approver=x", code=ExitCode.NEEDS_INPUT)
    assert e.category == "unsupported_fields"


def test_duplicate_field_exit_2():
    fail("Description=a", "description=b")
    fail("Description=a", "description=b")


def test_labels_literal_multi_option_resolved():
    (spec, raw), = resolve("labels=urgent,triage")
    assert serialize(spec, raw) == ["urgent", "triage"]
    (spec, raw), = resolve("labels=id:1")
    assert serialize(spec, raw) == ["id:1"]
    (spec, raw), = resolve("Teams=id:1,Blue")
    assert serialize(spec, raw) == [{"id": "1"}, {"id": "2"}]


def test_textarea_crlf_paragraphs():
    (spec, _raw), = resolve("description=a")
    two = serialize(spec, "a\r\n\r\nb")
    assert [p["content"] for p in two["content"]] == [
        [{"type": "text", "text": "a"}], [{"type": "text", "text": "b"}]]
    one = serialize(spec, "a\nb")
    assert len(one["content"]) == 1
    assert one["content"][0]["content"] == [
        {"type": "text", "text": "a"}, {"type": "hardBreak"}, {"type": "text", "text": "b"}]
    assert serialize(spec, "a")["content"][0]["content"] == [{"type": "text", "text": "a"}]


def test_offerable_includes_required_with_default():
    ids = [s.field_id for s in offerable(META)]
    assert "priority" in ids and "summary" not in ids and "assignee" not in ids
    assert "customfield_10020" not in ids
    assert all(not s.required for s in offerable(META))
    assert ids[:2] == ["description", "priority"]


@pytest.mark.parametrize("bad", ["x", "=x", " =x", "a=b\x00", "a=b\x1b", "a=b\u009bc", "a=b\u0080", "a=b\u009f", "a=" + "x" * 32769])
def test_request_validates_field_args(bad):
    for make in (lambda: AddRequest(summary="s", fields=[bad]),
                 lambda: SubRequest(parent="DEMO-1", summary="s", fields=[bad])):
        with pytest.raises(JbenchError) as e:
            make()
        assert (e.value.code, e.value.category) == (ExitCode.USAGE, "invalid_field_arg")


def test_request_accepts_multiline_and_default_empty():
    assert AddRequest(summary="s", fields=["d=a\r\nb\tc"]).fields == ["d=a\r\nb\tc"]
    assert AddRequest(summary="s").fields == []
