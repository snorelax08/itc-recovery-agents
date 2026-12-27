"""Reads a purchase register the way Tally writes it: CSV or fixed-width text, with any of its column names."""

from __future__ import annotations

import csv
import io
import re
from datetime import datetime

COLUMNS = {
    "voucher_type": ("voucher type", "vch type"),
    "supplier_name": ("particulars", "party name"),
    "invoice_no": ("supplier inv. no.", "supplier invoice no.", "ref no", "bill no."),
    "invoice_date": ("supplier inv. date", "supplier invoice date", "ref date", "bill date"),
    "supplier_gstin": ("gstin/uin", "party gstin", "gst registration no."),
    "taxable": ("taxable value", "assessable value", "value"),
    "igst": ("igst", "input igst", "integrated tax"),
    "cgst": ("cgst", "input cgst", "central tax"),
    "sgst": ("sgst", "input sgst", "state tax"),
}


class RegisterError(ValueError):
    pass


def iso(d: str) -> str:
    """Indian day-first dates to 2026-11-05. Anything unknown is left as it is."""
    for style in ("%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y", "%d-%b-%Y", "%d-%b-%y", "%d/%m/%y", "%d-%m-%y", "%d.%m.%Y"):
        try:
            return datetime.strptime(d.strip(), style).date().isoformat()
        except ValueError:
            continue
    return d.strip()


def _table(text: str) -> list[list[str]]:
    lines = [x for x in text.splitlines() if x.strip()]
    rule = next((i for i, x in enumerate(lines) if re.fullmatch(r"\s*-{10,}\s*", x)), None)
    if not rule:  # no dashed line, or nothing above it
        return list(csv.reader(io.StringIO("\n".join(lines))))
    return [re.split(r"\s{2,}", x.strip()) for x in [lines[rule - 1], *lines[rule + 1 :]]]


def is_tally(text: str) -> bool:
    return bool(re.search(r"voucher type|vch type", text[:3000], re.I))


def read(text: str) -> tuple[list[dict], int]:
    """Returns the purchases in this app's own column names, and how many other vouchers (debit notes) were left out."""
    head, *body = _table(text)
    names = [h.strip().lower() for h in head]
    at = {}
    for key, options in COLUMNS.items():
        found = next((names.index(o) for o in options if o in names), None)
        if found is None:
            raise RegisterError(f"no column for {key.replace('_', ' ')}. Columns found: {', '.join(head)}")
        at[key] = found
    rows, others = [], 0
    for n, line in enumerate(body, 1):
        if len(line) != len(head):
            raise RegisterError(f"row {n} has {len(line)} values for {len(head)} columns")
        r = {k: line[i].strip() for k, i in at.items()}
        if r["voucher_type"].lower() != "purchase":
            others += 1
            continue
        rows.append({**r, "invoice_date": iso(r["invoice_date"]), "narration": ""})
    return rows, others
