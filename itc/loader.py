"""Reads the input files. Only the purchase register and GSTR-2B are required.

The register can be in this app's own columns or a Tally export. The GSTR-2B layout is a trimmed version of the portal's JSON.
"""

from __future__ import annotations

import csv
import json
from datetime import date
from pathlib import Path

from .domain import Dataset, Filing, Note, Row
from .tally import RegisterError, is_tally, iso
from .tally import read as read_tally

FILES = ("purchase_register.csv", "gstr2b.json", "ims_actions.csv", "filing_status.csv", "notes.csv", "bills.csv")
REQUIRED = FILES[:2]


class InputError(ValueError):
    """A problem in an uploaded file, worded for the person who uploaded it."""


def _read_csv(path: Path) -> list[dict]:
    if not path.exists():
        return []
    with path.open(newline="", encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


def _num(row: dict, key: str, where: str) -> float:
    try:
        return round(float(str(row.get(key) or 0).replace(",", "")), 2)
    except ValueError as e:
        raise InputError(f"{where}: '{key}' is not a number: {row.get(key)!r}") from e


def _csv_rows(path: Path, kind: str, prefix: str, extra_key: str, lines: list[dict] | None = None) -> list[Row]:
    out = []
    for i, r in enumerate(_read_csv(path) if lines is None else lines, 1):
        where = f"{path.name} line {i + 1}"
        for col in ("supplier_gstin", "invoice_no"):
            if not (r.get(col) or "").strip():
                raise InputError(f"{where}: missing {col}")
        out.append(
            Row(
                f"{prefix}-{i:04d}",
                kind,
                r["supplier_gstin"].strip().upper(),
                (r.get("supplier_name") or "").strip(),
                r["invoice_no"].strip(),
                iso(r.get("invoice_date") or ""),
                *(_num(r, k, where) for k in ("taxable", "igst", "cgst", "sgst")),
                extra=(r.get(extra_key) or "").strip(),
            )
        )
    return out


def _register(path: Path) -> tuple[list[Row], list[str]]:
    text = path.read_text(encoding="utf-8-sig", errors="replace")
    if not is_tally(text):
        return _csv_rows(path, "books", "PR", "narration"), []
    try:
        lines, others = read_tally(text)
    except RegisterError as e:
        raise InputError(f"{path.name}: {e}") from e
    left_out = [f"{others} debit notes or other vouchers in the purchase register"] if others else []
    return _csv_rows(path, "books", "PR", "narration", lines), left_out


def _amounts(inv: dict) -> dict:
    """The portal gives amounts per tax rate. Adds them up when the invoice itself has no total."""
    if "txval" in inv:
        return inv
    items = inv.get("items") or []
    return {k: sum(float(i.get(k) or 0) for i in items) for k in ("txval", "igst", "cgst", "sgst")}


def _period(p: str) -> str:
    return f"{p[2:]}-{p[:2]}" if len(p) == 6 and p.isdigit() else p  # the portal writes 112026


def _cutoff(period: str) -> str:
    """GSTR-1 is due on the 11th of the next month. Rule 60(7)(i): GSTR-2B holds what was filed by the due date."""
    try:
        y, m = map(int, period.split("-"))
        return date(y + m // 12, m % 12 + 1, 11).isoformat()
    except ValueError:
        return ""


def load(folder: str | Path) -> Dataset:
    folder = Path(folder)
    for name in REQUIRED:
        if not (folder / name).exists():
            raise InputError(f"Missing required file: {name}")
    try:
        doc = json.loads((folder / "gstr2b.json").read_text(encoding="utf-8"))["data"]
        docs = doc["docdata"]
    except (json.JSONDecodeError, KeyError, TypeError) as e:
        raise InputError(f"gstr2b.json is not in the expected GSTR-2B layout ({e})") from e

    def flatten(section: str, items: str, number: str, kind: str, prefix: str) -> list[Row]:
        out: list[Row] = []
        for sup in docs.get(section, []):
            for inv in sup.get(items, []):
                where = f"gstr2b.json {section} {sup.get('ctin')} {inv.get(number)}"
                out.append(
                    Row(
                        f"{prefix}-{len(out) + 1:04d}",
                        kind,
                        sup["ctin"],
                        sup.get("trdnm", ""),
                        str(inv[number]),
                        iso(inv.get("dt", "")),
                        *(_num(_amounts(inv), k, where) for k in ("txval", "igst", "cgst", "sgst")),
                    )
                )
        return out

    books, left_out = _register(folder / "purchase_register.csv")
    period = _period(doc.get("rtnprd", ""))
    return Dataset(
        buyer_gstin=doc.get("gstin", ""),
        period=period,
        cutoff=doc.get("cutoff") or _cutoff(period),
        books=books,
        gstr2b=flatten("b2b", "inv", "inum", "gstr2b", "2B"),
        credit_notes=flatten("cdnr", "nt", "ntnum", "credit_note", "CN"),
        ims=_csv_rows(folder / "ims_actions.csv", "ims", "IMS", "action"),
        filings=[
            Filing(f"FS-{i:04d}", r["supplier_gstin"], r["period"], r["gstr1_status"], r.get("filed_on") or "")
            for i, r in enumerate(_read_csv(folder / "filing_status.csv"), 1)
        ],
        notes=[
            Note(f"N-{i:04d}", r["date"], r["supplier_gstin"], r["author"], r["text"])
            for i, r in enumerate(_read_csv(folder / "notes.csv"), 1)
        ],
        bills=_csv_rows(folder / "bills.csv", "bill", "BL", ""),
        unchecked=left_out,
    )
