"""Reads the five input files. The GSTR-2B layout is a trimmed version of the portal's JSON."""

from __future__ import annotations

import csv
import json
from pathlib import Path

from .domain import Dataset, Filing, Note, Row

FILES = ("purchase_register.csv", "gstr2b.json", "ims_actions.csv", "filing_status.csv", "notes.csv")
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


def _csv_rows(path: Path, kind: str, prefix: str, extra_key: str) -> list[Row]:
    out = []
    for i, r in enumerate(_read_csv(path), 1):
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
                r.get("invoice_date") or "",
                *(_num(r, k, where) for k in ("taxable", "igst", "cgst", "sgst")),
                extra=(r.get(extra_key) or "").strip(),
            )
        )
    return out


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
                        inv.get("dt", ""),
                        *(_num(inv, k, where) for k in ("txval", "igst", "cgst", "sgst")),
                    )
                )
        return out

    return Dataset(
        buyer_gstin=doc.get("gstin", ""),
        period=doc.get("rtnprd", ""),
        cutoff=doc.get("cutoff", ""),
        books=_csv_rows(folder / "purchase_register.csv", "books", "PR", "narration"),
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
    )
