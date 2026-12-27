"""Loads recorded evaluation runs, so the app can be explored without a model."""

from __future__ import annotations

import json
from pathlib import Path

from .agents import question, reported_row, template_message
from .domain import Cause
from .loader import load
from .matcher import Case, owner, rupees_at_stake
from .rules import rules_for
from .runner import _finish, _rule_finding, start
from .store import Store

ROOT = Path(__file__).resolve().parent.parent
RECORDED = [ROOT / "demo" / f"recorded_{m}.json" for m in ("supervisor", "single")]
SAMPLE = ROOT / "demo" / "inputs"


def import_all(store: Store) -> None:
    for path in RECORDED:
        import_recorded(store, path)


def import_recorded(store: Store, path: Path, folder: Path = SAMPLE) -> str | None:
    if not path.exists():
        return None
    doc = json.loads(path.read_text(encoding="utf-8"))
    if any(r["status"] == "recorded" and r["mode"] == doc["mode"] for r in store.runs()):
        return None
    ds = load(folder)
    run = start(store, str(folder), doc["mode"], doc["model"])
    saved = {c["id"]: c for c in doc["cases"]}
    for row in store.cases(run):
        case = Case(**row["data"])
        old = saved.get(case.id)
        if old:
            f = {**old["finding"], "rules": [c["id"] for c in rules_for(old["cause"])]}
            draft = question(ds, case) if old["cause"] == Cause.INSUFFICIENT_EVIDENCE else old["draft"] or ""
            store.set_case(run, case.id, status="done", answered_by=doc["mode"], cause=old["cause"], owner=owner(old["cause"]),
                           rupees=rupees_at_stake(ds, case, old["cause"]), finding=f, calls=old["calls"],
                           tokens=old["tokens"], seconds=old["seconds"], draft=draft,
                           draft_status="waiting" if draft else None)  # fmt: skip
            for s in old["steps"]:
                store.add_step(run, case.id, s["seq"], s["actor"], s["kind"], s["payload"], s["tokens"], s["seconds"])
        else:
            f = _rule_finding(case)
            store.add_step(run, case.id, 1, "rules", "finding", f)
            message = template_message(ds, case, f["cause"], reported_row(ds, f)) if owner(f["cause"]) == "supplier" else ""
            _finish(store, run, ds, case, "rules", f, message)
    store.set_run(run, status="recorded")
    return run
