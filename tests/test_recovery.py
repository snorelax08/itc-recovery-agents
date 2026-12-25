"""Kills a real process in the middle of a run and checks that nothing is lost or repeated."""

import json
import os
import subprocess
import sys
import time

import pytest
from conftest import Scripted, oracle

from itc.llm import ModelUnavailable
from itc.loader import load
from itc.runner import process, start
from itc.store import Store

URLS = ["sqlite"] + (["postgres"] if os.getenv("TEST_POSTGRES_URL") else [])


@pytest.fixture(params=URLS)
def url(request, tmp_path):
    return f"sqlite:///{tmp_path}/app.sqlite" if request.param == "sqlite" else os.environ["TEST_POSTGRES_URL"]


WORKER = """
import sys, time
sys.path[:0] = ["tests", "."]
from conftest import Scripted, oracle
from itc.loader import load
from itc.runner import process
from itc.store import Store
url, run, folder = sys.argv[1:4]
answer = oracle(load(folder))
def slow(*a):
    time.sleep(0.03)
    return answer(*a)
process(Store(url), run, Scripted(slow))
"""


@pytest.mark.parametrize("mode", ["single", "supervisor"])
def test_kill_and_resume(dev, url, mode):
    _, _, root = dev
    store = Store(url)
    clean = start(store, root / "in", mode)
    process(store, clean, Scripted(oracle(load(root / "in"))))
    want = {c["id"]: (c["cause"], c["calls"], c["tokens"]) for c in store.cases(clean)}

    run = start(store, root / "in", mode)
    kills = 0
    for _ in range(3):
        p = subprocess.Popen([sys.executable, "-c", WORKER, url, run, str(root / "in")], stderr=subprocess.DEVNULL)
        before = store.count_steps(run)
        deadline = time.time() + 30
        while store.count_steps(run) < before + 25 and p.poll() is None and time.time() < deadline:
            time.sleep(0.01)
        if p.poll() is None:
            p.kill()
            kills += 1
        p.wait()
    assert kills == 3 and store.run(run)["status"] == "running"

    assert process(store, run, Scripted(oracle(load(root / "in"))))["status"] == "done"
    # Same answers, and the same number of model calls counted: no finished step was paid for twice.
    assert {c["id"]: (c["cause"], c["calls"], c["tokens"]) for c in store.cases(run)} == want
    for c in store.cases(run):
        seqs = [s["seq"] for s in store.steps(run, c["id"])]
        assert seqs == list(range(1, len(seqs) + 1))


def test_model_outage_leaves_cases_to_retry(dev, store):
    _, _, root = dev
    run = start(store, root / "in", "single")
    down = Scripted(lambda *a: ModelUnavailable("down"))
    assert process(store, run, down)["status"] == "stopped"
    assert process(store, run, Scripted(oracle(load(root / "in"))))["status"] == "done"


def test_rules_mode_needs_no_model(dev, store):
    _, key, root = dev
    run = start(store, root / "in", "rules")
    assert process(store, run)["status"] == "done"
    assert len(store.cases(run)) == len(key)
    assert json.dumps(store.cases(run))
