"""Shared vocabulary: record types, causes, and who has to act on each cause."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from enum import StrEnum


class Cause(StrEnum):
    NO_ISSUE = "NO_ISSUE"
    SUPPLIER_NOT_FILED = "SUPPLIER_NOT_FILED"
    FILED_AFTER_CUTOFF = "FILED_AFTER_CUTOFF"
    INVOICE_NOT_REPORTED = "INVOICE_NOT_REPORTED"
    REPORTED_UNDER_OTHER_GSTIN = "REPORTED_UNDER_OTHER_GSTIN"
    SUPPLIER_REPORTING_ERROR = "SUPPLIER_REPORTING_ERROR"
    BOOKS_ENTRY_ERROR = "BOOKS_ENTRY_ERROR"
    CREDIT_NOTE_ADJUSTMENT = "CREDIT_NOTE_ADJUSTMENT"
    DUPLICATE_BOOKING = "DUPLICATE_BOOKING"
    HELD_IN_IMS = "HELD_IN_IMS"
    SPLIT_INVOICE = "SPLIT_INVOICE"
    MISSING_IN_BOOKS = "MISSING_IN_BOOKS"
    INSUFFICIENT_EVIDENCE = "INSUFFICIENT_EVIDENCE"


@dataclass(frozen=True)
class CauseInfo:
    owner: str  # supplier | us | nobody | human
    meaning: str
    next_step: str


CAUSES: dict[Cause, CauseInfo] = {
    Cause.NO_ISSUE: CauseInfo(
        "nobody",
        "Same invoice on both sides; only the invoice number is written in a different style.",
        "Accept the match.",
    ),
    Cause.SUPPLIER_NOT_FILED: CauseInfo(
        "supplier",
        "Filing record says the supplier has NOT filed GSTR-1 for the period.",
        "Ask the supplier to file GSTR-1.",
    ),
    Cause.FILED_AFTER_CUTOFF: CauseInfo(
        "nobody",
        "Supplier filed, but after the GSTR-2B cut-off, so the invoice lands in a later GSTR-2B.",
        "Wait for the next GSTR-2B, then claim.",
    ),
    Cause.INVOICE_NOT_REPORTED: CauseInfo(
        "supplier",
        "Supplier filed on time but left this invoice out, or put it under retail (B2C) sales without our GST number.",
        "Ask the supplier to add the invoice through GSTR-1A or the next GSTR-1.",
    ),
    Cause.REPORTED_UNDER_OTHER_GSTIN: CauseInfo(
        "supplier",
        "A note says the supplier reported it to another buyer: our other branch, a sister company, or another customer. Not for retail (B2C) sales.",
        "Ask the supplier to amend the recipient GSTIN.",
    ),
    Cause.SUPPLIER_REPORTING_ERROR: CauseInfo(
        "supplier",
        "GSTR-2B shows this invoice with a wrong amount or number, and the supplier admits the mistake.",
        "Ask the supplier to amend the invoice.",
    ),
    Cause.BOOKS_ENTRY_ERROR: CauseInfo(
        "us",
        "GSTR-2B is right. Our books have a wrong amount, number or GSTIN, and our team admits it or the GSTIN shows it.",
        "Correct the purchase entry.",
    ),
    Cause.CREDIT_NOTE_ADJUSTMENT: CauseInfo(
        "us",
        "The gap equals a credit note in GSTR-2B that was netted off in the books.",
        "Book the invoice and the credit note separately.",
    ),
    Cause.DUPLICATE_BOOKING: CauseInfo(
        "us", "The same bill was entered twice in our books, maybe with its number written differently. GSTR-2B has it once.", "Reverse the second entry; do not claim it."
    ),
    Cause.HELD_IN_IMS: CauseInfo(
        "us",
        "Our own team marked it Pending or Rejected in the Invoice Management System (IMS).",
        "Review the IMS action, then recompute GSTR-2B.",
    ),
    Cause.SPLIT_INVOICE: CauseInfo(
        "us",
        "One entry in our books equals two or more supplier invoices added together.",
        "Split the entry to match the supplier's invoices.",
    ),
    Cause.MISSING_IN_BOOKS: CauseInfo(
        "us",
        "Supplier reported it but it is not in our purchase register.",
        "Find the bill and book it, or reject it in IMS if it is not ours.",
    ),
    Cause.INSUFFICIENT_EVIDENCE: CauseInfo(
        "human", "Amounts or numbers differ and nobody admits the mistake, so the records do not show who is wrong.", "Ask the supplier. Add the reply below and it is checked again, or check the files again with the bill included."
    ),
}


def check_digit(first14: str) -> str:
    """The last character of a GSTIN is worked out from the other 14, so most typing mistakes can be seen."""
    marks = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"
    total = 0
    for i, ch in enumerate(first14):
        x = marks.index(ch) * (i % 2 + 1)
        total += x // 36 + x % 36
    return marks[-total % 36]


def valid_gstin(g: str) -> bool:
    shape = re.fullmatch(r"\d{2}[A-Z]{5}\d{4}[A-Z][A-Z0-9]{3}", g)
    return bool(shape) and check_digit(g[:14]) == g[14]


@dataclass(frozen=True)
class Row:
    """One line from any input file. `kind` is books | gstr2b | credit_note | ims | bill."""

    id: str
    kind: str
    gstin: str
    name: str
    number: str
    date: str
    taxable: float
    igst: float
    cgst: float
    sgst: float
    extra: str = ""

    @property
    def tax(self) -> float:
        return round(self.igst + self.cgst + self.sgst, 2)

    @property
    def total(self) -> float:
        return round(self.taxable + self.tax, 2)

    def brief(self) -> dict:
        out = {
            "id": self.id,
            "source": self.kind,
            "supplier_gstin": self.gstin,
            "invoice_no": self.number,
            "date": self.date,
            "taxable": self.taxable,
            "tax": self.tax,
        }
        if self.extra:
            out["detail"] = self.extra
        return out


@dataclass(frozen=True)
class Filing:
    id: str
    gstin: str
    period: str
    status: str
    filed_on: str


@dataclass(frozen=True)
class Note:
    id: str
    date: str
    gstin: str
    author: str
    text: str


@dataclass
class Dataset:
    buyer_gstin: str
    period: str
    cutoff: str
    books: list[Row]
    gstr2b: list[Row]
    credit_notes: list[Row]
    ims: list[Row]
    filings: list[Filing]
    notes: list[Note]
    bills: list[Row] = field(default_factory=list)  # what the supplier's own bill says, when we have it
    unchecked: list[str] = field(default_factory=list)  # what the files held that this app does not compare
    index: dict = field(default_factory=dict)

    def __post_init__(self):
        for group in (self.books, self.gstr2b, self.credit_notes, self.ims, self.filings, self.notes, self.bills):
            for item in group:
                self.index[item.id] = item
