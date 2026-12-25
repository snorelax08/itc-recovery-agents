"""Kills the worker at random moments, many times, and counts anything lost, repeated or changed.

Uses a scripted stand-in for the model: this measures the recovery machinery, not answer quality.
"""

import json
import random
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.path[:0] = ["tests", "."]
from conftest import Scripted, oracle  # noqa: E402
from test_recovery import WORKER  # noqa: E402

from eval.datagen import generate  # noqa: E402
from itc.loader import load  # noqa: E402
from itc.runner import process, start  # noqa: E402
from itc.store import Store  # noqa: E402


def drill(rounds: int, seed: int = 1) -> dict:
    rng = random.Random(seed)
    tmp = Path(tempfile.mkdtemp())
    generate("dev", 7, tmp / "in", tmp / "key.json")
    answer = oracle(load(tmp / "in"))
    store = Store(f"sqlite:///{tmp}/a.sqlite")
    want = {}
    for mode in ("single", "supervisor"):
        run = start(store, tmp / "in", mode)
        process(store, run, Scripted(answer))
        want[mode] = {c["id"]: (c["cause"], c["calls"], c["tokens"], c["draft"]) for c in store.cases(run)}
    out = {"runs": 0, "kills": 0, "runs_with_any_difference": 0, "differences": []}
    for i in range(rounds):
        mode = ("single", "supervisor")[i % 2]
        run = start(store, tmp / "in", mode)
        for _ in range(rng.randrange(1, 4)):
            p = subprocess.Popen([sys.executable, "-c", WORKER, store.url, run, str(tmp / "in")], stderr=subprocess.DEVNULL)
            # Half the kills land right after a step is written, which is where resuming is hardest.
            stop_at = store.count_steps(run) + rng.randrange(1, 40)
            while store.count_steps(run) < stop_at and p.poll() is None:
                time.sleep(0.001)
            if rng.random() < 0.5:
                time.sleep(rng.random() * 0.3)
            if p.poll() is None:
                p.kill()
                out["kills"] += 1
            p.wait()
        process(store, run, Scripted(answer))
        got = {c["id"]: (c["cause"], c["calls"], c["tokens"], c["draft"]) for c in store.cases(run)}
        diff = {k: [want[mode][k][:3], got[k][:3]] for k in got if got[k] != want[mode][k]}
        for c in store.cases(run):
            seqs = [s["seq"] for s in store.steps(run, c["id"])]
            if seqs != list(range(1, len(seqs) + 1)):
                diff[c["id"]] = ["steps", seqs]
        out["runs"] += 1
        if diff:
            out["runs_with_any_difference"] += 1
            out["differences"].append(diff)
    return out


if __name__ == "__main__":
    result = drill(int(sys.argv[1]) if len(sys.argv) > 1 else 20)
    Path("results").mkdir(exist_ok=True)
    Path("results/crash_drill.json").write_text(json.dumps(result, indent=1) + "\n")
    print(json.dumps(result, indent=1))
