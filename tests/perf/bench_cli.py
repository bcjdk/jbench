"""Cold-start CLI benchmark: 3 warm-ups + 20 timed subprocess runs each; prints p95.

Usage: uv run python tests/perf/bench_cli.py   (targets: --help <= 500 ms, list <= 1.0 s)
"""
import statistics
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).parent
CASES = {
    "jbench --help": ([sys.executable, "-c", "from jbench.cli.main import run; run()", "--help"], 0.5),
    "fake_launcher list": ([sys.executable, str(HERE / "fake_launcher.py"), "list"], 1.0),
}


def p95(xs):
    return statistics.quantiles(xs, n=20, method="inclusive")[-1]


for name, (cmd, target) in CASES.items():
    for i in range(23):
        t = time.perf_counter()
        subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL)
        dt = time.perf_counter() - t
        if i == 3:
            times = []
        if i >= 3:
            times.append(dt)
    v = p95(times)
    print(f"{name}: p95 {v * 1000:.0f} ms (median {statistics.median(times) * 1000:.0f} ms, "
          f"target {target * 1000:.0f} ms) {'OK' if v <= target else 'MISSED'}")
