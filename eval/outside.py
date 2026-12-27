"""Scores the fixed rules on synthetic cases made by someone else (huggingface.co/datasets/broman23/gst-recon-synthetic).

  python -m eval.outside dev-small.jsonl

Each case goes through the app's own file loader. No model is used. The file is not in this repo; download it first.
"""

import csv
import json
import re
import sys
import tempfile
from collections import Counter, defaultdict
from pathlib import Path

from itc.domain import Cause
from itc.loader import load
from itc.matcher import reconcile, same_amounts

SKIP = {"unpaid_180d"}  # needs the bank statement, which this app does not read


def unpack(case: dict, folder: Path, with_bills: bool) -> None:
    p = case["prompt"]
    register = re.search(r"=== PURCHASE REGISTER.*? ===\n(.*?)(?=\n=== )", p, re.S)[1]
    (folder / "purchase_register.csv").write_text(register, encoding="utf-8")
    period = re.search(r"Return period: (\d+)", p)[1]
    (folder / "gstr2b.json").write_text(re.search(rf"=== GSTR-2B period {period}.*? ===\n(.*?)(?=\n=== )", p, re.S)[1], encoding="utf-8")
    if with_bills:  # the true contents of each bill, so this does not measure reading scans
        with (folder / "bills.csv").open("w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow("supplier_gstin supplier_name invoice_no invoice_date taxable igst cgst sgst".split())
            for e in case["target"]["extractions"]:
                if e["doc_type"] == "invoice":
                    w.writerow([e["supplier_gstin"], e["supplier_name"], e["invoice_no"], str(e["invoice_date"])[:10],
                                e["taxable_value"], e["igst"], e["cgst"], e["sgst"]])  # fmt: skip


def seen_problem(ds, case) -> str:
    """Our case in the other author's words."""
    if case.rule_cause == Cause.DUPLICATE_BOOKING:
        return "duplicate"
    row = ds.index[case.subject_id]
    other = next((ds.index[i] for i in case.related if i.startswith("2B")), None)
    if not other:
        return "missing_in_2b"
    return "gstin_mismatch" if other.gstin != row.gstin else "amount_mismatch" if not same_amounts(other, row) else "number_differs"


def score(path: str, with_bills: bool) -> dict:
    hits: dict = defaultdict(Counter)
    verdicts: dict = defaultdict(Counter)
    misses, clean, entries, skipped = [], Counter(), 0, 0
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        case = json.loads(line)
        with tempfile.TemporaryDirectory() as tmp:
            unpack(case, Path(tmp), with_bills)
            ds = load(tmp)
        entries += len(ds.books)
        said: dict = defaultdict(set)
        for c in reconcile(ds).cases:
            row = ds.index[c.subject_id]
            if row.kind == "books":
                kind = seen_problem(ds, c)
                said[(row.number, row.taxable)].add(kind)
                verdicts[kind][f"{c.rule_cause}{'' if c.rule_confident else ' (unsure)'}"] += 1
        register = {(r.number, r.taxable, r.gstin): r for r in ds.books}
        docs = {e["doc_id"]: e for e in case["target"]["extractions"]}
        for m in case["target"]["matches"]:
            e = docs[m["doc_id"]]
            if e["doc_type"] != "invoice":
                skipped += 1  # credit notes: this app does not compare debit notes yet
                continue
            # The register row of this bill, whatever was mistyped in it.
            rows = [k for k in register if k[0] == e["invoice_no"] and abs(k[1] - e["taxable_value"]) <= 1] or [
                k for k in register if k[0] == e["invoice_no"]] or [k for k in register if abs(k[1] - e["taxable_value"]) <= 1]  # fmt: skip
            got = set().union(*(said.get(k[:2], set()) for k in rows[:1]))
            want = set(m["flags"]) - SKIP
            if "period_mismatch" in want:  # reported in another month, so it is simply absent from this month's file
                want = {"missing_in_2b"}
            for f in want:
                hits[f]["found" if f in got else "missed"] += 1
                if f not in got:
                    misses.append([case["case_id"], m["doc_id"], f, sorted(got)])
            if not want:
                clean["left alone" if not got else "number differs" if got == {"number_differs"} else "false alarm"] += 1
    return {"purchase_entries": entries, "credit_notes_not_checked": skipped, "problems": {k: dict(v) for k, v in sorted(hits.items())},
            "bills_without_a_flag": dict(clean), "missed": misses, "verdicts": {k: dict(v) for k, v in sorted(verdicts.items())}}  # fmt: skip


if __name__ == "__main__":
    out = {"file": Path(sys.argv[1]).name, "without_bills": score(sys.argv[1], False), "with_bills": score(sys.argv[1], True)}
    print(json.dumps(out, indent=1))
    if len(sys.argv) > 2:
        Path(sys.argv[2]).write_text(json.dumps(out, indent=1) + "\n")
