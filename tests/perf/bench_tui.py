"""Workspace benchmark (in-process Pilot, headless, synthetic FakeJira data); no network.

Usage: uv run python tests/perf/bench_tui.py   (targets at dataset M: keystroke <= 50 ms,
store change -> lane repaint <= 100 ms, cold first frame from snapshot <= 1.5 s; p95).
Misses are reported, never failed. Not collected by pytest (no test_ prefix).
"""
import asyncio
import statistics
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from fake_launcher import dataset, ctx  # noqa: I001

from jbench.cache import Snapshot
from jbench.store import BoardStore
from jbench.tui.app import JbenchApp
from jbench.tui.board import Board, Lane

SIZES = {"S": (10, 3), "M": (200, 30), "L": (2000, 300)}
TARGETS = {"keystroke": 0.05, "repaint": 0.1, "first frame": 1.5}


def p95(xs):
    return statistics.quantiles(xs, n=20, method="inclusive")[-1]


def build(size: str) -> JbenchApp:
    n, m = SIZES[size]
    fake = dataset(n, m)
    store = BoardStore()
    store.load_snapshot(Snapshot(list(fake.issues), datetime.now(UTC)))
    from jbench.context import AppContext
    return JbenchApp(AppContext.for_tests(fake, config=ctx().config_or_none()), store,
                     syncer_factory=lambda c, s: None)


def painted(app) -> bool:
    return any(la.text.plain for la in app.query(Lane))


async def settle(pilot):
    await pilot.pause()


async def until(cond, limit: float = 5.0) -> None:
    end = time.perf_counter() + limit
    while not cond():
        assert time.perf_counter() < end, "benchmark condition not met"
        await asyncio.sleep(0)


async def keystroke(app, key: str, char: str | None, done) -> float:
    """Key event dispatched to the focused widget -> the widget state/render input updated.
    (Headless: excludes terminal I/O; includes binding dispatch, store/selection update and the
    lane's re-render.)"""
    from textual import events
    t = time.perf_counter()
    app.post_message(events.Key(key, char))
    await until(done)
    return time.perf_counter() - t


async def in_process(size: str) -> dict[str, float]:
    app = build(size)
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        await app.run_action("focus_board")
        await settle(pilot)
        await pilot.press("down")  # warm-up
        board = app.query_one(Board)
        marks = lambda: sorted(la.lane.project.key + str(la.text.plain.count("»")) for la in app.query(Lane))
        times = []
        for i in range(50):  # alternate so tiny datasets never hit the end of the board
            before = (board.selection, marks())
            times.append(await keystroke(app, "up" if i % 2 else "down", None,
                                         lambda b=before: (board.selection, marks()) != b))
            await settle(pilot)
        await app.run_action("focus_console")
        await settle(pilot)
        box = app.query_one("#console-input")
        console = []
        for _ in range(50):
            n = len(box.value)
            console.append(await keystroke(app, "a", "a", lambda n=n: len(box.value) > n))
            await settle(pilot)
        visible = next(la for la in app.query(Lane) if la.text.plain)
        base = visible.lane.project.key
        issue = next(i for i in app.store.issues() if i.project.key == base)
        repaint = []
        for k in range(20):
            changed = issue.model_copy(update={"summary": f"changed {k}", "updated": datetime(2027, 1, 1 + k, tzinfo=UTC)})
            t = time.perf_counter()
            app.store.apply_issue(app.store.token(), changed)
            while f"changed {k}" not in visible.text.plain:
                await asyncio.sleep(0)
                await pilot.pause()
            repaint.append(time.perf_counter() - t)
    return {"keystroke (board down)": p95(times), "keystroke (console char)": p95(console),
            "store change -> lane repaint": p95(repaint)}


async def child(size: str) -> None:
    app = build(size)
    async with app.run_test(size=(120, 40)) as pilot:
        while not painted(app):
            await pilot.pause(0.005)
        print("FRAME", flush=True)


def cold(size: str) -> float:
    cmd = [sys.executable, __file__, "--child", size]
    times = []
    for _ in range(10):
        t = time.perf_counter()
        out = subprocess.run(cmd, check=True, capture_output=True, text=True)
        assert "FRAME" in out.stdout, out.stderr
        times.append(time.perf_counter() - t)  # includes interpreter start, imports, teardown
    return p95(times)


def verdict(name: str, v: float, size: str) -> str:
    target = TARGETS["keystroke" if name.startswith("keystroke") else "repaint" if "repaint" in name
                     else "first frame"]
    status = "n/a" if size != "M" else "OK" if v <= target else "MISSED"
    return f"{size}  {name}: p95 {v * 1000:.0f} ms (target at M {target * 1000:.0f} ms) {status}"


if __name__ == "__main__":
    if sys.argv[1:2] == ["--child"]:
        asyncio.run(child(sys.argv[2]))
        sys.exit(0)
    for size in SIZES:
        for name, v in asyncio.run(in_process(size)).items():
            print(verdict(name, v, size), flush=True)
        print(verdict("cold first frame (snapshot)", cold(size), size), flush=True)
