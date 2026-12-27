"""Bills as proof, GSTIN check digits, Tally exports, and asking when nothing settles it."""

import csv
import json

import pytest
from conftest import Scripted, legal, oracle

from itc.agents import message_problem, reported_row, template_message
from itc.domain import CAUSES, Cause, check_digit, valid_gstin
from itc.loader import InputError, load
from itc.matcher import reconcile
from itc.rules import LIBRARY, PASSAGE, SUPPORTS, keyword_rank, search_law
from itc.runner import dataset, process, start
from itc.store import Store

HEAD = "supplier_gstin supplier_name invoice_no invoice_date taxable igst cgst sgst".split()


def gstin(state="29", pan="ABCXD1234Q"):
    g = f"{state}{pan}1Z"
    return g + check_digit(g)


A, A_OTHER_STATE = gstin(), gstin("27")
A_TYPO = A[:8] + str((int(A[8]) + 3) % 10) + A[9:]


def files(folder, ours, theirs, bill=None, notes=()):
    """One invoice on each side: (gstin, number, taxable)."""
    folder.mkdir(exist_ok=True)

    def row(x):
        return [x[0], "Asha Traders", x[1], "2026-11-05", x[2], round(x[2] * 0.18, 2), 0, 0]

    def write(name, head, rows):
        with (folder / name).open("w", newline="") as f:
            csv.writer(f).writerows([head, *rows])

    write("purchase_register.csv", HEAD, [row(ours)])
    write("bills.csv", HEAD, [row(bill)] if bill else [])
    write("notes.csv", ["date", "supplier_gstin", "author", "text"], notes)
    inv = [{"ctin": theirs[0], "trdnm": "Asha Traders", "inv": [{"inum": theirs[1], "dt": "05-11-2026", "items": [
        {"txval": theirs[2], "igst": round(theirs[2] * 0.18, 2), "cgst": 0, "sgst": 0}]}]}] if theirs else []  # fmt: skip
    (folder / "gstr2b.json").write_text(json.dumps({"data": {"gstin": gstin("29", "ZZZXZ9999Z"), "rtnprd": "112026", "docdata": {"b2b": inv}}}))
    return folder


def only_case(folder):
    ds = load(folder)
    (case,) = reconcile(ds).cases
    return ds, case


def test_check_digit_matches_a_published_example():
    assert valid_gstin("27AAPFU0939F1ZV")  # the sample GSTIN used in public documentation
    assert not valid_gstin("27AAPFU0939F1ZW") and not valid_gstin("27AAPFU0933F1ZV") and not valid_gstin("hello")


def test_a_mistyped_gstin_is_ours_to_fix(tmp_path):
    _, case = only_case(files(tmp_path / "a", (A_TYPO, "S/1", 1000.0), (A, "S/1", 1000.0)))
    assert (case.rule_cause, case.rule_confident) == (Cause.BOOKS_ENTRY_ERROR, True)


def test_two_real_gstins_do_not_show_who_is_wrong(tmp_path):
    """The first version always blamed our books here. A third of such cases in outside data were the supplier's mistake."""
    _, case = only_case(files(tmp_path / "a", (A, "S/1", 1000.0), (A_OTHER_STATE, "S/1", 1000.0)))
    assert (case.rule_cause, case.rule_confident) == (Cause.INSUFFICIENT_EVIDENCE, False)


OURS, THEIRS = (A, "S/12", 1000.0), (A, "S/12", 1090.0)


@pytest.mark.parametrize("ours,theirs,bill,cause", [
    (OURS, THEIRS, OURS, Cause.SUPPLIER_REPORTING_ERROR),
    (OURS, THEIRS, THEIRS, Cause.BOOKS_ENTRY_ERROR),
    (OURS, THEIRS, (A, "S/12", 1200.0), Cause.INSUFFICIENT_EVIDENCE),
    ((A, "S/12", 1000.0), (A, "S/21", 1000.0), (A, "S/12", 1000.0), Cause.SUPPLIER_REPORTING_ERROR),
    ((A, "S/12", 1000.0), (A, "S/21", 1000.0), (A, "S/21", 1000.0), Cause.BOOKS_ENTRY_ERROR),
    ((A, "S/1", 1000.0), (A_OTHER_STATE, "S/1", 1000.0), (A, "S/1", 1000.0), Cause.SUPPLIER_REPORTING_ERROR),
])  # fmt: skip
def test_the_bill_shows_whose_copy_is_wrong(tmp_path, ours, theirs, bill, cause):
    ds, case = only_case(files(tmp_path / "a", ours, theirs, bill))
    assert (case.rule_cause, case.rule_confident) == (cause, True)
    if cause == Cause.SUPPLIER_REPORTING_ERROR:
        other = reported_row(ds, {"cause": cause, "evidence_ids": case.rule_evidence})
        text = template_message(ds, case, cause, other)
        assert "but you reported" in text
        assert message_problem(ds, case, text.split(" but you reported")[0], theirs=other) is None


def test_real_files_work_without_the_optional_ones(tmp_path):
    ds, case = only_case(files(tmp_path / "a", OURS, None))
    assert ds.period == "2026-11" and ds.cutoff == "2026-12-11"
    assert (case.rule_cause, case.rule_confident) == (Cause.INSUFFICIENT_EVIDENCE, False)


TALLY = f"""Pillai Traders
Purchase Register
Period: 11/2026

Voucher Date  Party Name             Vch Type    Vch No   Ref No  Ref Date   Party GSTIN      Invoice Value  Assessable Value  Input CGST  Input SGST  Input IGST  RCM
---------------------------------------------------------------------------------------------------------------------------------------------------------------------
   10-Nov-26  Asha Traders & Co LLP  Purchase    PUR/1    00320   06-Nov-26  {A}    1,18,000.00       1,00,000.00    9,000.00    9,000.00        0.00   No
   12-Nov-26  Asha Traders & Co LLP  Debit Note  DN/1     CN/7    11-Nov-26  {A}         118.00            100.00        9.00        9.00        0.00   No
"""


def test_tally_text_and_csv_exports(tmp_path):
    folder = files(tmp_path / "a", OURS, None)
    (folder / "purchase_register.csv").write_text(TALLY)
    ds = load(folder)
    (r,) = ds.books
    assert (r.name, r.number, r.date, r.taxable, r.cgst) == ("Asha Traders & Co LLP", "00320", "2026-11-06", 100000.0, 9000.0)
    assert "1 debit note" in ds.unchecked[0]
    (folder / "purchase_register.csv").write_text(
        "Date,Particulars,Voucher Type,Voucher No.,Bill No.,Bill Date,GST Registration No.,Total Amount,Value,Central Tax,State Tax,Integrated Tax\n"
        f'10/11/2026,Asha Traders,Purchase,P/1,00320,06/11/2026,{A},"1,18,000.00","1,00,000.00","9,000.00","9,000.00",0.00\n')
    assert load(folder).books[0].taxable == 100000.0
    (folder / "purchase_register.csv").write_text("Date,Voucher Type,Value\n1,Purchase,2\n")
    with pytest.raises(InputError, match="no column for supplier name"):
        load(folder)


@pytest.mark.parametrize("reply,cause", [
    ("Sorry, bill S/12 was left out of our GSTR-1.", Cause.INVOICE_NOT_REPORTED),
    ("We have not filed yet. Will file next week.", Cause.SUPPLIER_NOT_FILED),
    ("Will check and revert.", Cause.INSUFFICIENT_EVIDENCE),
])  # fmt: skip
def test_ask_then_look_again(tmp_path, reply, cause):
    store = Store(f"sqlite:///{tmp_path}/a.sqlite")
    run = start(store, files(tmp_path / "a", OURS, None), "rules")
    process(store, run)
    (c,) = store.cases(run)
    assert c["cause"] == Cause.INSUFFICIENT_EVIDENCE and "Did you report it" in c["draft"] and c["draft_status"] == "waiting"
    store.reply(run, c["id"], c["data"]["supplier_gstin"], "supplier", reply)
    assert store.run(run)["status"] == "running"  # so a crash here is picked up at the next start
    process(store, run)
    (c,) = store.cases(run)
    assert c["cause"] == cause and c["draft"]
    steps = store.steps(run, c["id"])
    assert [s["kind"] for s in steps] == ["finding", "reply", "finding"] and [s["seq"] for s in steps] == [1, 2, 3]


def test_the_agent_reads_the_reply_and_keeps_its_earlier_steps(tmp_path):
    from conftest import call, finding, say

    store = Store(f"sqlite:///{tmp_path}/a.sqlite")
    run = start(store, files(tmp_path / "a", OURS, None), "single")
    process(store, run, Scripted([call("read_notes"), say(x=1), finding("INSUFFICIENT_EVIDENCE", [], "nobody")]))
    (c,) = store.cases(run)
    before = len(store.steps(run, c["id"]))
    store.reply(run, c["id"], c["data"]["supplier_gstin"], "supplier", "It was skipped when our data was exported.")
    note = dataset(store, store.run(run)).notes[-1].id
    llm = Scripted([call("read_notes"), say(x=1), finding("INVOICE_NOT_REPORTED", [note]), *legal(), say(x=1)])
    process(store, run, llm)
    (c,) = store.cases(run)
    assert c["cause"] == Cause.INVOICE_NOT_REPORTED and c["finding"]["law"]["id"] == "Rule 36(4)"
    assert "skipped when our data" in json.dumps(llm.seen[1])
    seqs = [s["seq"] for s in store.steps(run, c["id"])]
    assert seqs == list(range(1, len(seqs) + 1)) and len(seqs) > before + 1


# -- law -----------------------------------------------------------------
def test_every_conclusion_has_a_real_passage_behind_it():
    assert set(SUPPORTS) == set(CAUSES)
    assert all(i in PASSAGE for ids in SUPPORTS.values() for i in ids)
    assert all(ids for c, ids in SUPPORTS.items() if c != Cause.INSUFFICIENT_EVIDENCE)
    assert all(p["url"].startswith("https://") and p["text"] and p["source"] for p in LIBRARY)


def test_law_text_keeps_the_official_words():
    text = PASSAGE["S 16(2)(aa)"]["text"]
    assert "furnished by the supplier in the statement of outward supplies" in text and "[" not in text
    assert PASSAGE["Rule 36(4)"]["source"] == "CGST Rules 2017, Rule 36(4)"


def test_search_finds_exact_clauses():
    assert keyword_rank("credit not available on motor vehicles")[0].startswith("S 17(5)")
    assert "Rule 36(4)" in [p["id"] for p in search_law("input tax credit invoice furnished by supplier FORM GSTR-1 communicated FORM GSTR-2B")]


def test_search_survives_a_missing_embedding_model(monkeypatch):
    class Broken:
        def embed(self, texts):
            raise RuntimeError("no such model")

    monkeypatch.setenv("EMBED_MODEL", "x")
    assert search_law("tax invoice", llm=Broken()) == search_law("tax invoice")


@pytest.mark.parametrize("pick,by", [("Rule 36(4)", "agent"), ("S 17(5)(h)", "code"), ("none", "code")])
def test_a_citation_that_does_not_fit_is_replaced(dev, pick, by):
    from itc.agents import Team
    from itc.tools import ToolBox

    ds, _, _ = dev
    case, log = reconcile(ds).cases[0], []
    s = {"finding": {"cause": "INVOICE_NOT_REPORTED", "evidence_ids": [], "reason": "r"}}
    out = Team(ds, case, Scripted(legal(pick)), ToolBox(ds), lambda *a: log.append(a)).law(s)
    assert out["finding"]["law"]["id"] == "Rule 36(4)" and out["finding"]["law"]["picked_by"] == by
    assert log[0][3]["pick"] == pick and out["calls"] == 2


def test_every_finished_case_cites_the_law(dev, store):
    ds, _, root = dev
    run = start(store, root / "in", "single")
    process(store, run, Scripted(oracle(ds)))
    for c in store.cases(run):
        assert bool(c["finding"].get("law")) == (c["cause"] != Cause.INSUFFICIENT_EVIDENCE)
        assert bool(c["draft"]) == (c["owner"] in ("supplier", "human"))
