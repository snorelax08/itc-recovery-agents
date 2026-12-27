import json

import pytest
from conftest import Scripted, call, finding, legal, oracle, say

from itc.agents import Team, answer_schema, build, message_problem, template_message
from itc.demo import SAMPLE
from itc.domain import Cause
from itc.llm import Reply
from itc.loader import load
from itc.matcher import reconcile
from itc.tools import NAMES, ToolBox, complete_evidence, guard, ids_in, impossible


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
        call("get_filing_status"), say(x="ready"),
        finding("SUPPLIER_NOT_FILED", []),  # the filing record is attached by code
        *legal(), say(x=1),  # unusable draft
    ])  # fmt: skip
    assert state["finding"]["cause"] == "SUPPLIER_NOT_FILED"
    assert ds.index[case.subject_id].number in state["draft"]  # fell back to the safe template
    assert [a[1] for a in log] == ["investigator", "tools", "investigator", "investigator", "guardrail", "law search", "drafter"]
    assert state["calls"] == 6 and state["tokens"] == 660
    assert state["finding"]["evidence_ids"] == [fs]


def test_unsupported_answer_is_sent_back_then_escalated(dev):
    bad = finding("HELD_IN_IMS", [])
    state, log, _, _ = run(dev, "not_filed_claims_filed", [say(x=1), bad, say(x=1), bad, say(x=1), bad])
    assert state["finding"]["cause"] == Cause.INSUFFICIENT_EVIDENCE and state["finding"]["escalated"]
    assert "draft" not in state


def disagreement(dev, decision):
    """The investigator blames the supplier; the blind second opinion blames our team."""
    case = case_of(dev, "books_amount")
    ids = [*case.related, *case.note_ids]
    return run(dev, "books_amount", [
        say(brief="Compare amounts."), call("search_gstr2b", "read_notes"), say(x="ready"),
        finding("SUPPLIER_REPORTING_ERROR", ids), finding("BOOKS_ENTRY_ERROR", ids, "our_team"),
        decision, *legal(), Reply(text="unusable draft"),
    ], mode="supervisor")  # fmt: skip


def test_second_opinion_is_blind(dev):
    _, _, _, llm = disagreement(dev, say(why="w", decision="neither"))
    assert "SUPPLIER_REPORTING_ERROR" not in llm.seen[4][1]["content"]


def test_supervisor_can_side_with_either_analyst(dev):
    causes = {disagreement(dev, say(why="w", decision=d))[0]["finding"]["cause"] for d in "AB"}
    assert causes == {"SUPPLIER_REPORTING_ERROR", "BOOKS_ENTRY_ERROR"}


def test_supervisor_passes_unsettled_cases_to_a_person(dev):
    state, *_ = disagreement(dev, say(why="Both possible.", decision="neither"))
    assert state["finding"]["escalated"] and "draft" not in state


def test_unsupported_second_opinion_is_ignored(dev):
    case = case_of(dev, "books_amount")
    ids = [*case.related, *case.note_ids]
    state, log, *_ = run(dev, "books_amount", [
        say(brief="b"), call("search_gstr2b", "read_notes"), say(x="ready"),
        finding("BOOKS_ENTRY_ERROR", ids, "our_team"), finding("HELD_IN_IMS", []), *legal(),
    ], mode="supervisor")  # fmt: skip
    assert state["finding"]["cause"] == "BOOKS_ENTRY_ERROR" and log[-2][2] == "ignored"


@pytest.mark.parametrize("kind", ["ims_held_claims_filed", "books_number", "restyled"])
def test_guard_knows_when_the_supplier_did_report_it(dev, kind):
    ds, _, _ = dev
    case = case_of(dev, kind)
    seen = true_evidence(dev, case)
    fs = [i for i in seen if i.startswith("FS")]
    assert "did report" in guard(ds, case, {"cause": "INVOICE_NOT_REPORTED", "evidence_ids": fs}, seen)


def test_budget_stops_an_endless_case(dev):
    state, *_ = run(dev, "books_amount", lambda m, tools, schema: call("read_notes") if tools else finding("HELD_IN_IMS", []))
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


def test_answers_can_only_cite_what_was_seen():
    assert answer_schema(["PR-1", "2B-2"])["properties"]["evidence_ids"]["items"]["enum"] == ["PR-1", "2B-2"]


def test_second_copy_is_not_waved_through(dev):
    """A copy of a bill has a look-alike in GSTR-2B, but that row already belongs to the first entry."""
    ds, _, _ = dev
    case = case_of(dev, "duplicate_restyled")
    seen = true_evidence(dev, case)
    b2b = next(i for i in seen if i.startswith("2B") and ds.index[i].taxable == ds.index[case.subject_id].taxable)
    assert "another entry" in guard(ds, case, {"cause": "NO_ISSUE", "evidence_ids": [b2b]}, seen)


def test_notes_are_never_added_for_the_agent(dev):
    ds, _, _ = dev
    case = case_of(dev, "other_gstin")
    ids = complete_evidence(ds, case, {"cause": "REPORTED_UNDER_OTHER_GSTIN", "evidence_ids": []}, true_evidence(dev, case))
    assert ids and not any(i.startswith("N") for i in ids)


def test_the_true_cause_is_never_ruled_out(dev):
    ds, key, _ = dev
    for case in reconcile(ds).cases:
        assert not impossible(ds, case, key[case.subject_id]["cause"], true_evidence(dev, case)), key[case.subject_id]


def test_ruled_out_causes_leave_the_menu():
    menu = answer_schema(["PR-1"], ["HELD_IN_IMS"])["properties"]["cause"]["enum"]
    assert "HELD_IN_IMS" not in menu and len(menu) == len(Cause) - 1


@pytest.mark.parametrize("case_id,draft", [
    ("C-PR-0033", "Dear Kaveri Chemicals 62, Your invoice KC62/0417 has a wrong invoice number. The supplier has reported it should be KC62/0147. Please amend the invoice."),
    ("C-PR-0040", "Dear Malhar Traders 60, Invoice MT60/0832 has a wrong number, it should be MT60/0823, as reported by you. Please amend it."),
    ("C-PR-0245", "Dear Malhar Chemicals 56, Invoice MC56/0182 should show a taxable value of Rs 2,273.00. Please amend it."),
])  # fmt: skip
def test_message_never_repeats_the_suppliers_wrong_figure(case_id, draft):
    """Real drafts asked the supplier to change the invoice to the wrong number. Code now states which figure is right."""
    ds = load(SAMPLE)
    case = next(c for c in reconcile(ds).cases if c.id == case_id)
    ours = ds.index[case.subject_id]
    theirs = next(ds.index[i] for i in case.related if i.startswith("2B"))
    facts = json.dumps({"supplier_reported": {"invoice_no": theirs.number, "taxable": theirs.taxable, "tax": theirs.tax}})
    assert "wrong figure" in message_problem(ds, case, draft, facts, theirs)
    text = template_message(ds, case, "SUPPLIER_REPORTING_ERROR", theirs)
    if theirs.number != ours.number:
        assert f"shows invoice number {ours.number}, but you reported {theirs.number}" in text
    else:
        assert f"shows taxable value Rs {ours.taxable:,.2f}, but you reported Rs {theirs.taxable:,.2f}" in text
    fine = f"Dear {ours.name}, please amend invoice {ours.number} so the taxable value is Rs {ours.taxable:,.2f}. Regards, Accounts team"
    assert message_problem(ds, case, fine, facts, theirs) is None


def test_drafter_falls_back_when_the_model_names_the_wrong_number():
    ds, log = load(SAMPLE), []
    case = next(c for c in reconcile(ds).cases if c.id == "C-PR-0040")
    theirs = next(i for i in case.related if i.startswith("2B"))
    llm = Scripted([Reply(text="Dear Malhar Traders 60, MT60/0832 should be MT60/0823. Regards, Accounts team")])
    state = Team(ds, case, llm, ToolBox(ds), lambda *a: log.append(a)).draft(
        {"finding": {"cause": "SUPPLIER_REPORTING_ERROR", "evidence_ids": [case.subject_id, theirs]}})  # fmt: skip
    assert "shows invoice number MT60/0832, but you reported MT60/0823" in state["draft"]
    assert "wrong figure" in log[0][3]["replaced_by_template"]
