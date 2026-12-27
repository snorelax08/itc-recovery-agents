"""The retrieval step: finds the passage of GST law behind a conclusion, so every explanation can cite its source.

The library holds official text, cut at sub-section and clause level (`law.json`, made by a script from CBIC pages),
plus short summaries of the portal's own guidance for things the law does not mention, such as IMS.

Keyword search (BM25) always works. If an embedding model is configured, its ranking can be merged in.
"""

from __future__ import annotations

import json
import logging
import math
import os
import re
from collections import Counter
from functools import lru_cache
from pathlib import Path

from .domain import Cause

log = logging.getLogger("itc")
HERE = Path(__file__).parent
CARDS: list[dict] = json.loads((HERE / "rule_cards.json").read_text(encoding="utf-8"))  # plain-words summaries
BY_ID = {c["id"]: c for c in CARDS}
_LAW = json.loads((HERE / "law.json").read_text(encoding="utf-8"))
FETCHED: str = _LAW["fetched"]
LIBRARY: list[dict] = _LAW["passages"] + [
    {**c, "id": f"Guide {c['id'][1:]}", "kind": "guidance"} for c in CARDS if c["id"] != "R01"  # R01 restates Rule 36(4)
]
PASSAGE = {p["id"]: p for p in LIBRARY}
STOP = set("a an the of to in is it on and or for by if be does do what when how my our we i not has have was can".split())

QUERY = {
    Cause.SUPPLIER_NOT_FILED: "buyer credit only when supplier has reported invoice in GSTR-1 and it reached GSTR-2B",
    Cause.FILED_AFTER_CUTOFF: "supplier files late, invoice moves to a later month's GSTR-2B created on the 14th",
    Cause.INVOICE_NOT_REPORTED: "supplier adds a missed invoice after filing through GSTR-1A or later GSTR-1",
    Cause.REPORTED_UNDER_OTHER_GSTIN: "supplier corrects invoice after filing through GSTR-1A or later GSTR-1",
    Cause.SUPPLIER_REPORTING_ERROR: "supplier corrects invoice after filing through GSTR-1A or later GSTR-1",
    Cause.HELD_IN_IMS: "record buyer keeps pending or rejects in IMS does not enter GSTR-2B",
}

# Which passages can stand behind which conclusion, best one first. I read the passages and wrote this list; no tax
# professional has reviewed it. Code uses it to reject a citation that does not fit, whoever chose it.
SUPPORTS: dict[Cause, list[str]] = {
    Cause.NO_ISSUE: ["Rule 36(4)", "S 16(2)(aa)", "Rule 46(b)"],
    Cause.SUPPLIER_NOT_FILED: ["S 37(1)", "Rule 36(4)", "S 16(2)(aa)"],
    Cause.FILED_AFTER_CUTOFF: ["Rule 60(7)(i)", "Rule 60(8)", "Guide 02", "Rule 36(4)", "S 16(2)(aa)"],
    Cause.INVOICE_NOT_REPORTED: ["Rule 36(4)", "S 16(2)(aa)", "S 37(1)", "S 37(3)", "Rule 60(7)(iia)", "Guide 07"],
    Cause.REPORTED_UNDER_OTHER_GSTIN: ["S 37(3)", "S 16(2)(aa)", "Rule 36(4)", "Rule 60(7)(iia)", "Guide 07", "Rule 46(d)"],
    Cause.SUPPLIER_REPORTING_ERROR: ["S 37(3)", "Rule 60(7)(iia)", "Guide 07", "S 16(2)(aa)", "Rule 36(4)"],
    Cause.BOOKS_ENTRY_ERROR: ["Rule 36(2)", "S 16(2)(a)", "Rule 36(1)", "Rule 46(a)", "Rule 46(b)", "Rule 46(k)", "Rule 46(m)"],
    Cause.CREDIT_NOTE_ADJUSTMENT: ["S 34(1)", "S 34(2)", "Rule 53(1A)(g)", "Rule 53(1A)(h)"],
    Cause.DUPLICATE_BOOKING: ["Rule 46(b)", "S 16(2)(a)", "S 16(1)", "Rule 36(1)", "Rule 36(2)"],
    Cause.HELD_IN_IMS: ["Guide 05", "Guide 06", "Guide 03"],
    Cause.SPLIT_INVOICE: ["Rule 46(b)", "S 16(2)(a)", "Rule 36(1)", "Rule 36(2)"],
    Cause.MISSING_IN_BOOKS: ["S 16(2)(a)", "S 16(2)(b)", "Rule 36(1)", "S 16(4)"],
    Cause.INSUFFICIENT_EVIDENCE: [],  # no conclusion, so nothing to cite
}


def law_by_code(cause: str) -> dict | None:
    """The first passage on the list. Used when fixed rules settle a case, or when an agent's choice does not fit."""
    ids = SUPPORTS[Cause(cause)]
    return {"id": ids[0], "picked_by": "code"} if ids else None


# People ask in everyday words; the law does not use them. Each everyday word also searches for the legal ones.
LEGAL = {
    "vendor": "supplier", "seller": "supplier", "buyer": "recipient registered person", "customer": "recipient",
    "bill": "invoice", "itc": "input tax credit", "credit": "input tax credit", "claim": "avail entitled take",
    "upload": "furnish details outward supplies", "report": "furnish details outward supplies", "sale": "outward supplies",
    "file": "furnish", "late": "due date", "deadline": "due date", "last": "after", "correct": "rectify error omission",
    "mistake": "error omission", "wrong": "error omission rectify", "fix": "rectify error", "amend": "rectify amended",
    "missed": "omission", "car": "motor vehicle", "gstin": "goods services tax identification number", "pay": "payment",
    "unique": "consecutive serial number unique", "statement": "gstr-2b", "2b": "gstr-2b", "3b": "gstr-3b", "month": "tax period",
}  # fmt: skip


def _stem(w: str) -> str:
    if w[0].isdigit() or "-" in w:
        return w
    for end, new in (("ies", "y"), ("ied", "y"), ("ing", ""), ("ed", ""), ("s", ""), ("e", "")):
        if w.endswith(end) and len(w) - len(end) >= 3:
            w = w[: -len(end)] + new
            break
    return w.removesuffix("e") if len(w) > 4 else w


def _words(text: str) -> list[str]:
    return [_stem(w) for w in re.findall(r"[a-z0-9]+(?:-[a-z0-9]+)*", text.lower()) if w not in STOP]


_LEGAL = {_stem(k): _words(v) for k, v in LEGAL.items()}


def _query(text: str) -> dict[str, float]:
    """The words to look for. Words added from the dictionary count half."""
    asked = _words(text)
    out = {w: 0.5 for q in asked for w in _LEGAL.get(q, [])}
    return out | dict.fromkeys(asked, 1.0)


@lru_cache(maxsize=2)
def _corpus(which: str):
    docs = [Counter(_words(f"{c['title']} {c['title']} {c['text']}")) for c in _shelf(which)]
    df = Counter(w for d in docs for w in d)
    avg = sum(sum(d.values()) for d in docs) / len(docs)
    return docs, df, avg


def _shelf(which: str) -> list[dict]:
    return CARDS if which == "cards" else LIBRARY


def keyword_rank(query: str, which: str = "library") -> list[str]:
    docs, df, avg = _corpus(which)
    words = _query(query)
    scores = []
    for card, d in zip(_shelf(which), docs, strict=True):
        n, s = sum(d.values()), 0.0
        for w, weight in words.items():
            if w in d:
                idf = math.log(1 + (len(docs) - df[w] + 0.5) / (df[w] + 0.5))
                s += weight * idf * d[w] * 2.2 / (d[w] + 1.2 * (0.25 + 0.75 * n / avg))
        scores.append((-s, card["id"]))
    return [i for _, i in sorted(scores)]


_VECTORS: dict[str, list] = {}  # the library's vectors, worked out once per embedding model


def embedding_rank(query: str, embed, name: str = "") -> list[str]:
    if name not in _VECTORS or not name:
        texts = [f"{c['title']}. {c['text']}" for c in LIBRARY]
        _VECTORS[name] = [v for i in range(0, len(texts), 16) for v in embed(texts[i : i + 16])]
    q = embed([query])[0]

    def cos(v):
        return sum(a * b for a, b in zip(v, q, strict=True)) / (math.hypot(*v) * math.hypot(*q) or 1)

    near = [cos(v) for v in _VECTORS[name]]
    return [LIBRARY[i]["id"] for i in sorted(range(len(LIBRARY)), key=lambda i: -near[i])]


def merged_rank(query: str, embed, name: str = "") -> list[str]:
    """Reciprocal rank fusion of the two rankings."""
    score: Counter = Counter()
    for ranking in (keyword_rank(query), embedding_rank(query, embed, name)):
        for pos, i in enumerate(ranking):
            score[i] += 1 / (60 + pos)
    return [i for i, _ in sorted(score.items(), key=lambda x: (-x[1], x[0]))]


def rules_for(cause: str, k: int = 2) -> list[dict]:
    """Plain-words summaries for the page and the message writer."""
    query = QUERY.get(Cause(cause))
    return [BY_ID[i] for i in keyword_rank(query, "cards")[:k]] if query else []


def search_law(query: str, k: int = 5, llm=None) -> list[dict]:
    """The closest passages. Uses meaning as well as words when EMBED_MODEL is set, and words alone if that fails."""
    name = os.getenv("EMBED_MODEL", "")
    if llm is not None and name:
        try:
            return [PASSAGE[i] for i in merged_rank(query, llm.embed, name)[:k]]
        except Exception as e:  # the search must not stop a case
            log.warning("embedding search failed, using keywords: %s", e)
    return [PASSAGE[i] for i in keyword_rank(query)[:k]]
