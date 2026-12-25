"""Runs one slice of the comparison and saves every answer and step.

  python -m eval.evaluate --split dev --mode single --repeat 1 --shard 1/2 --out results/raw/x.json

This script reads only the input files. Scoring against the answer key happens separately, in eval/score.py.
"""

import argparse
import json
import logging
import os
import tempfile
import time
from pathlib import Path

from sqlalchemy import delete

from eval.datagen import generate
from itc.llm import LLM
from itc.runner import process, start
from itc.store import Store, cases
from itc.tools import ToolBox

SEEDS = {"dev": 7, "test": 11}


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--split", choices=SEEDS, required=True)
    p.add_argument("--mode", choices=["rules", "single", "supervisor"], required=True)
    p.add_argument("--repeat", type=int, default=1)
    p.add_argument("--shard", default="1/1")
    p.add_argument("--limit", type=int, default=0)
    p.add_argument("--faults", type=float, default=0.1, help="share of tool calls that fail on purpose")
    p.add_argument("--out", required=True)
    a = p.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")

    work = Path(tempfile.mkdtemp())
    generate(a.split, SEEDS[a.split], work / "in", work / "elsewhere" / "key.json")
    (work / "elsewhere" / "key.json").unlink()  # not needed here, so it does not exist while agents run

    os.environ["LLM_SEED"] = str(a.repeat)
    llm = LLM.from_env()
    store = Store(f"sqlite:///{work}/run.sqlite")
    run = start(store, work / "in", a.mode, llm.model if llm else "")
    k, n = map(int, a.shard.split("/"))
    rows = store.cases(run)
    unclear = [c["id"] for c in rows if not c["data"]["rule_confident"]]
    keep = set(unclear[k - 1 :: n][: a.limit or None]) if a.mode != "rules" else {c["id"] for c in rows}
    if a.mode == "rules" and a.shard != "1/1":
        raise SystemExit("rules mode is not sharded")
    store._do(delete(cases).where(cases.c.run_id == run, cases.c.id.not_in(keep)))

    from itc.loader import load

    box = ToolBox(load(work / "in"), fault_rate=0 if a.mode == "rules" else a.faults, seed=a.repeat * 100 + k)
    t = time.time()
    status = process(store, run, llm, box)
    out = {
        "split": a.split, "seed": SEEDS[a.split], "mode": a.mode, "repeat": a.repeat, "shard": a.shard,
        "model": llm.model if llm and a.mode != "rules" else None, "status": status, "wall_seconds": round(time.time() - t, 1),
        "tool_failures_injected": box.retries, "fault_rate": box.fault_rate,
        "unclear_ids": unclear,
        "cases": [{**c, "steps": store.steps(run, c["id"])} for c in store.cases(run)],
    }  # fmt: skip
    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    Path(a.out).write_text(json.dumps(out, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    done = [c for c in out["cases"] if c["status"] == "done"]
    print(f"{a.mode} r{a.repeat} {a.shard}: {len(done)}/{len(out['cases'])} cases in {out['wall_seconds']}s")


if __name__ == "__main__":
    main()
