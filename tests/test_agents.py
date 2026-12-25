import pytest
from conftest import Scripted, call, oracle, say

from itc.agents import Team, build, message_problem, template_message
from itc.domain import Cause
from itc.matcher import reconcile
from itc.tools import NAMES, ToolBox, guard, ids_in


def case_of(dev, kind):
    ds, key, _ = dev
    return next(c for c in reconcile(ds).cases if key[c.subject_id]["kind"] == kind)


def run(dev, kind, replies, mode="single", **box):
    ds, _, _ = dev
    case, log = case_of(dev, kind), []
    llm = Scripted(replies)
    tools = ToolBox(ds, **box)
    state = build(mode, Team(ds, case, llm, tools, lambda *a: log.append(a))).invoke({"seq": 0}, {"recursion_limit": 60})
    return state, log, case, llm


def true_evidence(dev, case):
    """Collects every id the tools can show for a case."""
    box = ToolBox(dev[0])
    return set().union(*(ids_in(box.call(case, n, {})) for n in NAMES))


def test_guard_accepts_the_true_cause_for_every_kind(dev):
    """If this fails, the guardrail would block a correct answer."""
    ds, key, _ = dev
    for case in reconcile(ds).cases:
        truth, seen = key[case.subject_id]["cause"], true_evidence(dev, case)
        if truth == "SPLIT_INVOICE":
            ids = case.related
        elif truth in ("BOOKS_ENTRY_ERROR", "SUPPLIER_REPORTING_ERROR", "NO_ISSUE", "CREDIT_NOTE_ADJUSTMENT"):
            ids = [*case.related, *case.note_ids]
        else:
            ids = sorted(seen)
        assert set(ids) <= seen, (key[case.subject_id], ids, seen)
        assert guard(ds, case, {"cause": truth, "evidence_ids": ids}, seen) is None, key[case.subject_id]


def test_guard_rejects_ids_that_were_never_seen(dev):
    ds, _, _ = dev
    case = case_of(dev, "not_filed_claims_filed")
    assert "no tool returned" in guard(ds, case, {"cause": "SUPPLIER_NOT_FILED", "evidence_ids": ["FS-9999"]}, set())


def test_guard_rejects_blaming_a_side_without_a_note(dev):
    ds, _, _ = dev
    case = case_of(dev, "amount_unexplained")
    seen = true_evidence(dev, case)
    f = {"cause": "SUPPLIER_REPORTING_ERROR", "evidence_ids": [case.related[0]]}
    assert "note" in guard(ds, case, f, seen)


def test_single_agent_gathers_evidence_and_writes_to_the_supplier(dev):
    ds, _, _ = dev
    case = case_of(dev, "not_filed_claims_filed")
    fs = next(f.id for f in ds.filings if f.gstin == case.supplier_gstin)
    state, log, _, _ = run(dev, "not_filed_claims_filed", [
        call("get_filing_status"),
        call("submit_finding", cause="SUPPLIER_NOT_FILED", evidence_ids=[fs], reason="Not filed."),
        say(x=1),  # unusable draft
    ])  # fmt: skip
    assert state["finding"]["cause"] == "SUPPLIER_NOT_FILED"
    assert ds.index[case.subject_id].number in state["draft"]  # fell back to the safe template
    assert [a[1] for a in log] == ["investigator", "tools", "investigator", "guardrail", "drafter"]
    assert state["calls"] == 3 and state["tokens"] == 330


def test_unsupported_answer_is_sent_back_then_escalated(dev):
    bad = call("submit_finding", cause="HELD_IN_IMS", evidence_ids=[], reason="guess")
    state, log, _, _ = run(dev, "not_filed_claims_filed", [bad, bad, bad])
    assert state["finding"]["cause"] == Cause.INSUFFICIENT_EVIDENCE and state["finding"]["escalated"]
    assert "draft" not in state


def test_supervisor_retries_after_an_objection_then_accepts(dev):
    ds, _, _ = dev
    case = case_of(dev, "books_amount")
    ids = [*case.related, *case.note_ids]
    state, log, _, llm = run(dev, "books_amount", [
        say(brief="Compare amounts."),
        call("search_gstr2b"), call("read_notes"),
        call("submit_finding", cause="SUPPLIER_REPORTING_ERROR", evidence_ids=ids, reason="supplier wrong"),
        say(problem="Our own team admits the mistake.", verdict="disagree", better_cause="BOOKS_ENTRY_ERROR"),
        say(why="Checker is right.", decision="retry", instruction="Read who wrote the note."),
        call("submit_finding", cause="BOOKS_ENTRY_ERROR", evidence_ids=ids, reason="our typing error"),
        say(problem="none", verdict="agree", better_cause="BOOKS_ENTRY_ERROR"),
    ], mode="supervisor")  # fmt: skip
    assert state["finding"]["cause"] == "BOOKS_ENTRY_ERROR"
    assert "Read who wrote the note" in llm.seen[-2][-1]["content"]


def test_supervisor_escalates_when_they_keep_disagreeing(dev):
    case = case_of(dev, "books_amount")
    ids = [*case.related, *case.note_ids]
    answer = call("submit_finding", cause="SUPPLIER_REPORTING_ERROR", evidence_ids=ids, reason="x")
    no = say(problem="wrong side", verdict="disagree", better_cause="BOOKS_ENTRY_ERROR")
    state, *_ = run(dev, "books_amount", [
        say(brief="b"), call("search_gstr2b"), call("read_notes"), answer, no,
        say(why="w", decision="retry", instruction="i"), answer, no,
    ], mode="supervisor")  # fmt: skip
    assert state["finding"]["escalated"]


def test_budget_stops_an_endless_case(dev):
    state, *_ = run(dev, "books_amount", lambda *a: call("read_notes"))
    assert state["finding"]["escalated"] and state["calls"] <= 14


def test_tools_survive_outages(dev):
    ds, _, _ = dev
    box = ToolBox(ds, fault_rate=0.3, seed=1)
    case = case_of(dev, "books_amount")
    results = [box.call(case, "read_notes", {}) for _ in range(60)]
    assert box.retries > 10
    assert sum("error" in r for r in results) <= 3


def test_notes_are_labelled_untrusted(dev):
    ds, _, _ = dev
    assert "Untrusted" in ToolBox(ds).call(case_of(dev, "injected"), "read_notes", {})["warning"]


@pytest.mark.parametrize("cause", ["SUPPLIER_NOT_FILED", "INVOICE_NOT_REPORTED", "REPORTED_UNDER_OTHER_GSTIN",
                                   "SUPPLIER_REPORTING_ERROR"])  # fmt: skip
def test_message_check(dev, cause):
    ds, _, _ = dev
    case = case_of(dev, "omitted_admitted")
    good = template_message(ds, case, cause)
    assert message_problem(ds, case, good) is None
    assert "unknown figures" in message_problem(ds, case, good + " Pay Rs 98765 by 31 Jan.")


@pytest.mark.parametrize("mode", ["single", "supervisor"])
def test_every_kind_runs_to_an_answer(dev, mode):
    ds, _, _ = dev
    for case in reconcile(ds).cases:
        team = Team(ds, case, Scripted(oracle(ds)), ToolBox(ds), lambda *a: None)
        state = build(mode, team).invoke({"seq": 0}, {"recursion_limit": 60})
        assert state["finding"]["cause"] in set(Cause)
