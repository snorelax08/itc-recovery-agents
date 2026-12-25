"""Small retrieval step over official GST rules, so every explanation can cite its source.

Keyword search (BM25) always works. If an embedding model is configured, its ranking is
merged in. `eval/retrieval.py` measures whether that actually helps.
"""

from __future__ import annotations

import json
import math
import re
from collections import Counter
from functools import lru_cache
from pathlib import Path

from .domain import Cause

CARDS: list[dict] = json.loads((Path(__file__).parent / "rule_cards.json").read_text(encoding="utf-8"))
BY_ID = {c["id"]: c for c in CARDS}
STOP = set("a an the of to in is it on and or for by if be does do what when how my our we i not has have was can".split())

QUERY = {
    Cause.SUPPLIER_NOT_FILED: "buyer credit only when supplier has reported invoice in GSTR-1 and it reached GSTR-2B",
    Cause.FILED_AFTER_CUTOFF: "supplier files late, invoice moves to a later month's GSTR-2B created on the 14th",
    Cause.INVOICE_NOT_REPORTED: "supplier adds a missed invoice after filing through GSTR-1A or later GSTR-1",
    Cause.REPORTED_UNDER_OTHER_GSTIN: "supplier corrects invoice after filing through GSTR-1A or later GSTR-1",
    Cause.SUPPLIER_REPORTING_ERROR: "supplier corrects invoice after filing through GSTR-1A or later GSTR-1",
    Cause.HELD_IN_IMS: "record buyer keeps pending or rejects in IMS does not enter GSTR-2B",
}


def _words(text: str) -> list[str]:
    return [w.rstrip("s") for w in re.findall(r"[a-z0-9]+(?:-[a-z0-9]+)*", text.lower()) if w not in STOP]


@lru_cache(maxsize=1)
def _corpus():
    docs = [Counter(_words(f"{c['title']} {c['title']} {c['text']}")) for c in CARDS]
    df = Counter(w for d in docs for w in d)
    avg = sum(sum(d.values()) for d in docs) / len(docs)
    return docs, df, avg


def keyword_rank(query: str) -> list[str]:
    docs, df, avg = _corpus()
    scores = []
    for card, d in zip(CARDS, docs, strict=True):
        n, s = sum(d.values()), 0.0
        for w in set(_words(query)):
            if w in d:
                idf = math.log(1 + (len(docs) - df[w] + 0.5) / (df[w] + 0.5))
                s += idf * d[w] * 2.2 / (d[w] + 1.2 * (0.25 + 0.75 * n / avg))
        scores.append((-s, card["id"]))
    return [i for _, i in sorted(scores)]


def embedding_rank(query: str, embed) -> list[str]:
    vectors = embed([f"{c['title']}. {c['text']}" for c in CARDS] + [query])
    q = vectors[-1]

    def cos(v):
        return sum(a * b for a, b in zip(v, q, strict=True)) / (math.hypot(*v) * math.hypot(*q) or 1)

    return [CARDS[i]["id"] for i in sorted(range(len(CARDS)), key=lambda i: -cos(vectors[i]))]


def merged_rank(query: str, embed) -> list[str]:
    """Reciprocal rank fusion of the two rankings."""
    score: Counter = Counter()
    for ranking in (keyword_rank(query), embedding_rank(query, embed)):
        for pos, i in enumerate(ranking):
            score[i] += 1 / (60 + pos)
    return [i for i, _ in sorted(score.items(), key=lambda x: (-x[1], x[0]))]


def rules_for(cause: str, k: int = 2) -> list[dict]:
    query = QUERY.get(Cause(cause))
    return [BY_ID[i] for i in keyword_rank(query)[:k]] if query else []
