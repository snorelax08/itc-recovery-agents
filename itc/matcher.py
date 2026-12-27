"""Step 1: plain code. Matches the easy invoices, then turns every leftover into a case.

Each case also carries the best answer rules alone can give, and whether that answer is
certain. Certain cases never reach a model.
"""

from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import asdict, dataclass, field
from itertools import combinations

from rapidfuzz.distance import DamerauLevenshtein

from .domain import CAUSES, Cause, Dataset, Row, valid_gstin

TOLERANCE = 1.0  # rupees, per amount


def normalise(number: str) -> str:
    s = re.sub(r"[^A-Z0-9]", "", number.upper())
    return s.lstrip("0") if s.isdigit() else s


def serial(number: str) -> str:
    """The running number inside an invoice number, without year or prefix: 'TS4/0045' -> '45'."""
    parts = [p for p in re.split(r"[^0-9]+", re.sub(r"\b\d{2}-\d{2}\b", " ", number)) if p]
    return parts[-1].lstrip("0") if parts else ""


def close(a: float, b: float) -> bool:
    return abs(a - b) <= TOLERANCE


def same_amounts(a: Row, b: Row) -> bool:
    return all(close(getattr(a, h), getattr(b, h)) for h in ("taxable", "igst", "cgst", "sgst"))


@dataclass
class Case:
    id: str
    subject_id: str
    supplier_gstin: str
    supplier_name: str
    summary: str
    related: list[str] = field(default_factory=list)
    note_ids: list[str] = field(default_factory=list)
    rule_cause: str = Cause.INSUFFICIENT_EVIDENCE
    rule_confident: bool = False
    rule_evidence: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class Result:
    matched: list[tuple[str, str]]
    cases: list[Case]


def notes_for(ds: Dataset, row: Row, settled: set[tuple[str, str]]) -> list:
    """This supplier's notes, minus those that only talk about invoices already matched."""
    out = []
    for n in ds.notes:
        if n.gstin != row.gstin:
            continue
        named = [serial(x) for x in re.findall(r"\b[A-Z]{1,3}\d+/\d{3,4}\b", n.text)]
        if not named or serial(row.number) in named or any((n.gstin, x) not in settled for x in named):
            out.append(n)
    return out


# Official records settle these whatever anyone writes, so notes do not send them to a model.
RECORD_DECIDES = {
    Cause.HELD_IN_IMS, Cause.SUPPLIER_NOT_FILED, Cause.FILED_AFTER_CUTOFF, Cause.CREDIT_NOTE_ADJUSTMENT,
    Cause.SPLIT_INVOICE, Cause.DUPLICATE_BOOKING,
}  # fmt: skip

KEYWORDS = [
    (r"your .*(gstin|registration|branch|entity|office)|other gstin", Cause.REPORTED_UNDER_OTHER_GSTIN),
    (r"we typed|on our side|entered here|mistake by us|typing mistake", Cause.BOOKS_ENTRY_ERROR),
    (r"our return shows|we reported|our software|our gstr-1.*should be|will amend", Cause.SUPPLIER_REPORTING_ERROR),
    (r"left out|not uploaded|retail|b2c|forgot|missed in", Cause.INVOICE_NOT_REPORTED),
    (r"(not|haven't|yet to) (yet )?(been )?fil(e|ed)\b.*|return is pending|will file", Cause.SUPPLIER_NOT_FILED),
    (r"same bill|second copy|booked again", Cause.DUPLICATE_BOOKING),
]


def keyword_cause(notes: list, allowed: set[Cause]) -> tuple[Cause | None, list[str]]:
    for n in notes:
        for pattern, cause in KEYWORDS:
            if cause in allowed and re.search(pattern, n.text, re.I):
                return cause, [n.id]
    return None, []


def bill_for(ds: Dataset, ours: Row, theirs: Row) -> Row | None:
    """The supplier's bill for this pair. It has to fit one side by number, or by supplier, date and amounts."""
    for b in ds.bills:
        same_supplier = b.gstin in (ours.gstin, theirs.gstin) or b.gstin[2:12] in (ours.gstin[2:12], theirs.gstin[2:12])
        if same_supplier and (normalise(b.number) in (normalise(ours.number), normalise(theirs.number))
                              or any(b.date == r.date and same_amounts(b, r) for r in (ours, theirs))):  # fmt: skip
            return b
    return None


def says(bill: Row, row: Row) -> bool:
    """True if the bill agrees with this row on supplier, number and amounts."""
    return bill.gstin == row.gstin and normalise(bill.number) == normalise(row.number) and same_amounts(bill, row)


def _money(x: float) -> str:
    return f"Rs {x:,.2f}"


def _investigate(ds: Dataset, row: Row, matched_books: dict[str, Row], free: list[Row], first_seen: dict,
                 settled: set[tuple[str, str]]) -> Case:  # fmt: skip
    case = Case(f"C-{row.id}", row.id, row.gstin, row.name, "")
    notes = notes_for(ds, row, settled)
    case.note_ids = [n.id for n in notes]

    def done(cause: Cause, sure: bool, related: list[str], why: str, evidence: list[str] | None = None, proof=False) -> Case:
        case.rule_cause = cause
        case.rule_confident = proof or (sure and (not notes or cause in RECORD_DECIDES))
        case.related = related
        case.rule_evidence = [row.id, *(evidence if evidence is not None else related)]
        case.summary = why
        return case

    def by_bill(other: Row, why: str) -> Case | None:
        """The bill is what both sides copied from, so it shows whose copy is wrong. No admission is needed."""
        bill = bill_for(ds, row, other)
        if not bill:
            return None
        us, them = says(bill, row), says(bill, other)
        cause = {(True, False): Cause.SUPPLIER_REPORTING_ERROR, (False, True): Cause.BOOKS_ENTRY_ERROR}.get((us, them))
        verdict = {Cause.SUPPLIER_REPORTING_ERROR: "The bill agrees with our books.", Cause.BOOKS_ENTRY_ERROR: "The bill agrees with GSTR-2B."}
        if us and them:  # the same invoice, only written in two styles
            return done(Cause.NO_ISSUE, True, [other.id, bill.id], f"{why} The bill agrees with both.", proof=True)
        text = verdict.get(cause, "The bill agrees with neither side, so a person must look.")
        return done(cause or Cause.INSUFFICIENT_EVIDENCE, True, [other.id, bill.id], f"{why} {text}", proof=True)

    base = f"Invoice {row.number} ({_money(row.taxable)} + tax {_money(row.tax)})"

    held = [i for i in ds.ims if i.gstin == row.gstin and normalise(i.number) == normalise(row.number)
            and i.extra.lower() in ("pending", "rejected")]  # fmt: skip
    if held:
        return done(Cause.HELD_IN_IMS, True, [held[0].id], f"{base} is in our books but not in GSTR-2B.")

    original = first_seen.get((row.gstin, normalise(row.number)))
    if original and original.id != row.id and same_amounts(original, row):
        return done(Cause.DUPLICATE_BOOKING, True, [original.id], f"{base} appears twice in our books.")

    supplier_rows = [b for b in free if b.gstin == row.gstin]
    same_no = next((b for b in supplier_rows if normalise(b.number) == normalise(row.number)), None)
    if same_no:
        gap = round(same_no.taxable - row.taxable, 2)
        why = f"{base} is {_money(same_no.taxable)} in GSTR-2B. Difference {_money(abs(gap))}."
        for cn in ds.credit_notes:
            if cn.gstin == row.gstin and close(cn.taxable, gap):
                return done(Cause.CREDIT_NOTE_ADJUSTMENT, True, [same_no.id, cn.id], why)
        for k in (2, 3):
            for combo in combinations(supplier_rows, k):
                if same_no in combo and close(sum(b.taxable for b in combo), row.taxable):
                    return done(Cause.SPLIT_INVOICE, True, [b.id for b in combo], why)
        if case_by_bill := by_bill(same_no, why):
            return case_by_bill
        cause, ev = keyword_cause(notes, {Cause.BOOKS_ENTRY_ERROR, Cause.SUPPLIER_REPORTING_ERROR})
        return done(cause or Cause.INSUFFICIENT_EVIDENCE, False, [same_no.id], why, [same_no.id, *ev])

    def number_gap(b: Row) -> int:
        return DamerauLevenshtein.distance(normalise(b.number), normalise(row.number))

    elsewhere = [b for b in free if b.gstin != row.gstin and close(b.taxable, row.taxable)
                 and (number_gap(b) == 0 or (number_gap(b) <= 2 and b.gstin[2:12] == row.gstin[2:12] and same_amounts(b, row)))]  # fmt: skip
    if elsewhere:
        other = min(elsewhere, key=number_gap)
        why = f"{base} is in GSTR-2B under a different supplier GSTIN, {other.gstin}."
        if case_by_bill := by_bill(other, why):
            return case_by_bill
        if valid_gstin(other.gstin) and not valid_gstin(row.gstin) and number_gap(other) == 0:
            return done(Cause.BOOKS_ENTRY_ERROR, True, [other.id], f"{why} The GSTIN in our books fails its check digit.")
        # Both numbers can be real: suppliers have one GSTIN per state and sometimes report from the wrong one.
        cause, ev = keyword_cause(notes, {Cause.BOOKS_ENTRY_ERROR, Cause.SUPPLIER_REPORTING_ERROR})
        return done(cause or Cause.INSUFFICIENT_EVIDENCE, False, [other.id], why, [other.id, *ev])

    twins = [b for b in supplier_rows if same_amounts(b, row)]
    if twins:
        t = twins[0]
        why = f"{base} is not in GSTR-2B, but {t.number} from the same supplier has the same amount."
        if number_gap(t) <= 2 or serial(t.number) == serial(row.number):
            if case_by_bill := by_bill(t, why):
                return case_by_bill
        if serial(t.number) == serial(row.number):
            return done(Cause.NO_ISSUE, False, [t.id], why)
        if DamerauLevenshtein.distance(normalise(t.number), normalise(row.number)) <= 2:
            cause, ev = keyword_cause(notes, {Cause.BOOKS_ENTRY_ERROR, Cause.SUPPLIER_REPORTING_ERROR})
            return done(cause or Cause.INSUFFICIENT_EVIDENCE, False, [t.id], why, [t.id, *ev])

    copies = [m for m in matched_books.values() if m.gstin == row.gstin and m.date == row.date and same_amounts(m, row)]
    if copies:
        why = f"{base} is not in GSTR-2B. Our books also have {copies[0].number} for the same date and amount."
        cause, ev = keyword_cause(notes, {Cause.DUPLICATE_BOOKING, Cause.INVOICE_NOT_REPORTED})
        fallback = Cause.DUPLICATE_BOOKING if serial(copies[0].number) == serial(row.number) else None
        cause = cause or fallback or Cause.INVOICE_NOT_REPORTED
        return done(cause, False, [copies[0].id], why, [copies[0].id, *ev])

    why = f"{base} is in our books but not in GSTR-2B."
    filing = next((f for f in ds.filings if f.gstin == row.gstin and f.period == ds.period), None)
    if filing and filing.status.lower() == "not filed":
        return done(Cause.SUPPLIER_NOT_FILED, True, [filing.id], why)
    if filing and filing.filed_on > ds.cutoff:
        return done(Cause.FILED_AFTER_CUTOFF, True, [filing.id], why)
    cause, ev = keyword_cause(notes, {Cause.REPORTED_UNDER_OTHER_GSTIN, Cause.INVOICE_NOT_REPORTED}
                              | (set() if filing else {Cause.SUPPLIER_NOT_FILED}))  # fmt: skip
    if filing:
        return done(cause or Cause.INVOICE_NOT_REPORTED, True, [filing.id], why, [filing.id, *ev])
    return done(cause or Cause.INSUFFICIENT_EVIDENCE, False, [], why, ev)


def reconcile(ds: Dataset) -> Result:
    by_key: dict[tuple, list[Row]] = defaultdict(list)
    for b in ds.gstr2b:
        by_key[(b.gstin, normalise(b.number))].append(b)
    matched: list[tuple[str, str]] = []
    matched_books: dict[str, Row] = {}
    first_seen: dict[tuple, Row] = {}
    used: set[str] = set()
    left: list[Row] = []
    for row in ds.books:
        key = (row.gstin, normalise(row.number))
        first_seen.setdefault(key, row)
        hit = next((b for b in by_key[key] if b.id not in used and same_amounts(row, b)), None)
        if hit:
            used.add(hit.id)
            matched.append((row.id, hit.id))
            matched_books[row.id] = row
        else:
            left.append(row)
    free = [b for b in ds.gstr2b if b.id not in used]
    settled = {(r.gstin, serial(r.number)) for r in matched_books.values()}
    cases = [_investigate(ds, row, matched_books, free, first_seen, settled) for row in left]
    explained = {i for c in cases for i in c.related}
    for b in free:
        if b.id in explained:
            continue
        notes = notes_for(ds, b, settled)
        cases.append(
            Case(
                f"C-{b.id}", b.id, b.gstin, b.name,
                f"Supplier reported invoice {b.number} ({_money(b.taxable)} + tax {_money(b.tax)}); "
                "it is not in our books.",
                [], [n.id for n in notes], Cause.MISSING_IN_BOOKS, not notes, [b.id],
            )
        )  # fmt: skip
    return Result(matched, cases)


def rupees_at_stake(ds: Dataset, case: Case, cause: str) -> float:
    """Tax credit affected by this case. Always computed by code, never by a model."""
    row = ds.index[case.subject_id]
    if cause == Cause.NO_ISSUE:
        return 0.0
    if case.related and case.related[0].startswith("2B") and cause != Cause.SPLIT_INVOICE:
        other = ds.index[case.related[0]]
        gap = round(abs(other.tax - row.tax), 2)
        if gap > TOLERANCE:
            return gap
    return row.tax


def owner(cause: str) -> str:
    return CAUSES[Cause(cause)].owner
