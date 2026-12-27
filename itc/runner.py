"""Runs a reconciliation from start to finish, and picks up where it stopped after a crash."""

from __future__ import annotations

import contextlib
import json
import logging
import uuid

from .agents import Team, build, question, reported_row, template_message
from .domain import Cause, Dataset, Note
from .llm import LLM, ModelUnavailable
from .loader import load
from .matcher import Case, owner, reconcile, rupees_at_stake
from .rules import law_by_code, rules_for
from .store import Store
from .tools import ToolBox

log = logging.getLogger("itc")
MODES = ("rules", "single", "supervisor")


@contextlib.contextmanager
def checkpointer(url: str):
    if url.startswith("postgres"):
        from langgraph.checkpoint.postgres import PostgresSaver

        with PostgresSaver.from_conn_string(url) as cp:
            cp.setup()
            yield cp
    else:
        from langgraph.checkpoint.sqlite import SqliteSaver

        with SqliteSaver.from_conn_string(url.removeprefix("sqlite:///") + ".checkpoints") as cp:
            yield cp


def start(store: Store, folder: str, mode: str, model: str = "") -> str:
    """Matches invoices and records the cases. Raises InputError on a bad file."""
    if mode not in MODES:
        raise ValueError(f"mode must be one of {MODES}")
    ds = load(folder)
    result = reconcile(ds)
    run_id = uuid.uuid4().hex[:10]
    stats = {
        "invoices": len(ds.books), "matched": len(result.matched), "cases": len(result.cases),
        "period": ds.period, "unchecked": ds.unchecked, "matched_tax": round(sum(ds.index[a].tax for a, _ in result.matched), 2),
    }  # fmt: skip
    store.add_run(run_id, mode, model, str(folder), stats, [{"id": c.id, "data": c.to_dict()} for c in result.cases])
    return run_id


def dataset(store: Store, run: dict) -> Dataset:
    """The uploaded files, plus any answers that came in since."""
    ds = load(run["folder"])
    for r in store.replies(run["id"]):
        note = Note(f"N-R{r['id']}", r["at"][:10], r["gstin"], r["author"], r["text"])
        ds.notes.append(note)
        ds.index[note.id] = note
    return ds


def _finish(store: Store, run_id: str, ds, case: Case, by: str, finding: dict, draft: str = "", **spent) -> None:
    cause = finding["cause"]
    finding = {"law": law_by_code(cause), **finding, "rules": [c["id"] for c in rules_for(cause)]}
    if cause == Cause.INSUFFICIENT_EVIDENCE:  # nobody can be told to fix anything yet, so ask
        draft = question(ds, case)
    store.set_case(
        run_id, case.id, status="done", answered_by=by, cause=cause, owner=owner(cause),
        rupees=rupees_at_stake(ds, case, cause), finding=finding, draft=draft,
        draft_status="waiting" if draft else None, **spent,
    )  # fmt: skip


def _rule_finding(case: Case) -> dict:
    return {"cause": str(case.rule_cause), "evidence_ids": case.rule_evidence, "reason": "Decided by fixed rules."}


def process(store: Store, run_id: str, llm: LLM | None = None, tools: ToolBox | None = None) -> dict:
    """Works through unfinished cases. Safe to call again after a crash."""
    run = store.run(run_id)
    if not run:
        raise KeyError(run_id)
    ds = dataset(store, run)
    answered = {r["case_id"]: r["id"] for r in store.replies(run_id)}
    fresh = {c.id: c for c in reconcile(ds).cases} if answered else {}
    tools = tools or ToolBox(ds)
    mode = run["mode"]
    if mode != "rules" and llm is None:
        raise ModelUnavailable("Set LLM_BASE_URL to use the AI modes, or choose rules only.")
    store.set_run(run_id, status="running")
    failed = 0
    with checkpointer(store.url) as cp:
        for row in store.cases(run_id):
            if row["status"] == "done":
                continue
            case = Case(**row["data"])
            before = 0
            if case.id in answered:  # look again with the reply on file, and keep the earlier steps
                case = fresh.get(case.id, case)
                store.set_case(run_id, case.id, data=case.to_dict())
                before = max(s["seq"] for s in store.steps(run_id, case.id) if s["kind"] == "reply")
            if mode == "rules" or case.rule_confident:
                f = _rule_finding(case)
                message = template_message(ds, case, f["cause"], reported_row(ds, f)) if owner(f["cause"]) == "supplier" else ""
                store.add_step(run_id, case.id, before + 1, "rules", "finding", f)
                _finish(store, run_id, ds, case, "rules", f, message)
                continue
            store.set_case(run_id, case.id, status="working")

            def record(seq, actor, kind, payload, tokens, seconds, case_id=case.id):
                store.add_step(run_id, case_id, seq, actor, kind, payload, tokens, seconds)

            graph = build(mode, Team(ds, case, llm, tools, record), cp)
            config = {"configurable": {"thread_id": f"{run_id}:{case.id}" + (f":{answered[case.id]}" if before else "")}, "recursion_limit": 60}
            snapshot = graph.get_state(config)
            try:
                # Do not trust `snapshot.next` here: if the process died after a step's result was written
                # but before its checkpoint, `next` is empty although steps remain, and the evidence check
                # was skipped. The graph sets `done` itself in its last node. See tests/test_recovery.py.
                if snapshot.values.get("done"):
                    state = snapshot.values
                else:
                    state = graph.invoke(None if snapshot.values else {"seq": before}, config, durability="sync")
            except ModelUnavailable as e:
                failed += 1
                store.set_case(run_id, case.id, status="failed", finding={"error": str(e)})
                log.warning("case %s: %s", case.id, e)
                if failed >= 3:
                    break
                continue
            _finish(store, run_id, ds, case, mode, state["finding"], state.get("draft", ""),
                    calls=state.get("calls", 0), tokens=state.get("tokens", 0), seconds=state.get("seconds", 0.0))  # fmt: skip
            log.info("%s %s calls=%s tokens=%s seconds=%s", case.id, state["finding"]["cause"], state.get("calls"),
                     state.get("tokens"), state.get("seconds"))  # fmt: skip
    left = [c for c in store.cases(run_id) if c["status"] != "done"]
    status = "done" if not left else "stopped"
    store.set_run(run_id, status=status)
    log.info(json.dumps({"run": run_id, "status": status, "unfinished": len(left)}))
    return {"status": status, "unfinished": len(left)}


def unfinished_runs(store: Store) -> list[str]:
    return [r["id"] for r in store.runs() if r["status"] == "running"]


__all__ = ["MODES", "Cause", "process", "start", "unfinished_runs"]
