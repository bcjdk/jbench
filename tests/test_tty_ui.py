import os
import subprocess
import sys
import time

import click
import pytest

from jbench.errors import NeedsInput
from jbench.ui import TtyUi


async def test_tty_ui_noninteractive_raises_needs_input():
    ui = TtyUi(interactive=False)
    for coro in (ui.choose("t", ["a"]), ui.ask_text("p"), ui.confirm("c")):
        with pytest.raises(NeedsInput) as e:
            await coro
        assert e.value.message.startswith("input required: ")


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX pty and signals")
def test_ctrl_c_at_init_prompt_exits_130(tmp_path):
    import pty
    import select
    import signal

    master, slave = pty.openpty()
    env = {k: v for k, v in os.environ.items() if not k.startswith(("JBENCH_", "XDG_"))}
    env["HOME"] = str(tmp_path)  # platformdirs resolves under HOME: no real config is read
    p = subprocess.Popen([sys.executable, "-m", "jbench", "init"], stdin=slave, stdout=slave,
                         stderr=slave, env=env, close_fds=True)
    os.close(slave)
    try:
        buf, deadline = b"", time.monotonic() + 15
        while b"site URL" not in buf:
            assert time.monotonic() < deadline, buf
            if select.select([master], [], [], 0.1)[0]:
                buf += os.read(master, 1024)
        p.send_signal(signal.SIGINT)
        assert p.wait(timeout=5) == 130
    finally:
        if p.poll() is None:
            p.kill()
            p.wait()
        os.close(master)


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX signals")
async def test_prompt_keeps_ignored_sigint():
    import signal

    seen = []
    old = signal.signal(signal.SIGINT, signal.SIG_IGN)  # e.g. a parent shell's `nohup`/`&`
    try:
        ui = TtyUi(interactive=True)
        await ui._run("p", lambda: seen.append(signal.getsignal(signal.SIGINT)))
        assert seen == [signal.SIG_IGN]
        assert signal.getsignal(signal.SIGINT) is signal.SIG_IGN
    finally:
        signal.signal(signal.SIGINT, old)


async def test_ask_fields_noninteractive_lists_names():
    from jbench.services.fields import FieldSpec

    specs = [FieldSpec(field_id="a", name="Due date", kind="date", required=True),
             FieldSpec(field_id="b", name="Te\x1b[31mam", kind="text", required=True)]
    with pytest.raises(NeedsInput) as e:
        await TtyUi(interactive=False).ask_fields("DEMO", specs, {})
    assert e.value.message == "input required: DEMO needs Due date, Te[31mam"


async def test_ask_fields_interactive_reasks_and_prefills(monkeypatch):
    from jbench.models import AllowedValue
    from jbench.services.fields import FieldSpec

    specs = [FieldSpec(field_id="d", name="Due", kind="date", required=True),
             FieldSpec(field_id="o", name="Team", kind="option", required=True,
                       options=[AllowedValue(id="7", name="Red"), AllowedValue(id="8", name="Blue")]),
             FieldSpec(field_id="m", name="Comp", kind="multi_option", required=True,
                       options=[AllowedValue(id="7", name="Red"), AllowedValue(id="8", name="Blue")])]
    answers = iter(["bad", "2026-02-01", "2", "1,2"])
    monkeypatch.setattr(click.termui, "visible_prompt_func", lambda p="": next(answers))
    out = await TtyUi(interactive=True).ask_fields("DEMO", specs, {})
    assert out == {"d": "2026-02-01", "o": "8", "m": ["7", "8"]}


async def test_ask_fields_prefill_used_as_defaults(monkeypatch):
    from jbench.models import AllowedValue
    from jbench.services.fields import FieldSpec

    opts = [AllowedValue(id="7", name="Red"), AllowedValue(id="8", name="Blue")]
    specs = [FieldSpec(field_id="d", name="Due", kind="date", required=True),
             FieldSpec(field_id="o", name="Team", kind="option", required=True, options=opts),
             FieldSpec(field_id="m", name="Comp", kind="multi_option", required=True, options=opts)]
    monkeypatch.setattr(click.termui, "visible_prompt_func", lambda p="": "")
    values = {"d": "2026-03-04", "o": "8", "m": ["7", "8"]}
    out = await TtyUi(interactive=True).ask_fields("DEMO", specs, values)
    assert out == values


async def test_ask_fields_dedupes_multi_picks(monkeypatch):
    from jbench.models import AllowedValue
    from jbench.services.fields import FieldSpec

    opts = [AllowedValue(id="7", name="Red"), AllowedValue(id="8", name="Blue")]
    spec = FieldSpec(field_id="m", name="Comp", kind="multi_option", required=True, options=opts)
    monkeypatch.setattr(click.termui, "visible_prompt_func", lambda p="": "2,1,2")
    assert await TtyUi(interactive=True).ask_fields("DEMO", [spec], {}) == {"m": ["8", "7"]}


async def test_ask_fields_noninteractive_title_sanitized():
    from jbench.services.fields import FieldSpec

    spec = FieldSpec(field_id="a", name="A", kind="text", required=True)
    with pytest.raises(NeedsInput) as e:
        await TtyUi(interactive=False).ask_fields("DE\x1b]8;;x\x07MO", [spec], {})
    assert "\x1b" not in e.value.message and "\x07" not in e.value.message
