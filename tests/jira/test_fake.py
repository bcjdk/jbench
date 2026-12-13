from jbench.jira.fake import FakeJira
from tests.helpers import DEMO, ME, OTHER, mk


async def test_fake_filters_assignee_vs_creator():
    f = FakeJira([mk(1, assignee=ME, creator=OTHER), mk(2, assignee=OTHER, creator=ME)], [DEMO])
    a = await f.search("assignee = currentUser()")
    c = await f.search("creator = currentUser()")
    assert [i.key for i in a.issues] == ["DEMO-1"]
    assert [i.key for i in c.issues] == ["DEMO-2"]
    t = await f.search('assignee = currentUser() AND text ~ "zzz"')
    assert t.issues == []


async def test_fake_paginates():
    f = FakeJira([mk(i, assignee=ME) for i in range(1, 6)], [DEMO], page_size=2)
    seen, tok = [], None
    while True:
        p = await f.search("assignee = currentUser()", page_token=tok)
        seen += [i.key for i in p.issues]
        if p.is_last:
            assert p.next_page_token is None
            break
        tok = p.next_page_token
    assert seen == [f"DEMO-{i}" for i in range(1, 6)]
