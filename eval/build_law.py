"""Cuts official CBIC pages into citable passages and writes itc/law.json.

  python -m eval.build_law pages.json     # pages.json: [{"url": ..., "text": ...}]

The words are not changed. Amendment footnotes, footnote numbers and their square brackets are dropped, because
they are notes by the publisher and not the law itself. A clause keeps the opening words it depends on.
"""

import json
import re
import sys
from pathlib import Path

FETCHED = "2026-12-27"
LONG = 1100
FOOTNOTE = re.compile(r"^(?:\\?\*\s*Enforced|1\.\s*(?:Substituted|Inserted|Omitted|Enforced))", re.M)


def clean(text: str) -> str:
    text = FOOTNOTE.split(text, maxsplit=1)[0].replace("\\*", "*")
    text = re.sub(r"\d*\[\*+\]|\d*\[?\([a-z0-9]+\)\s*\*{3,}\]?", "", text)  # omitted parts
    text = re.sub(r"(?<![\w(])\d{1,2}\[", "", text).replace("[", "").replace("]", "")
    text = re.sub(r"(?<!\n)\n(?!\n)", " ", text)
    return re.sub(r"[^\S\n]+", " ", text).replace(" ,", ",").strip()


def label(par: str, pattern: str) -> str | None:
    m = re.match(pattern, par)
    return m[1] if m else None


ORDER = {"letters": [chr(97 + i) for i in range(26)], "roman": "i ii iii iv v vi vii viii ix x".split()}
NTH = ["first", "second", "third", "fourth", "fifth", "sixth", "seventh"]


def clauses(ps: list[str]) -> tuple[list[str], list[list[str]]]:
    """Splits one sub-section into its opening words and its clauses: (a), (aa), (b) or (i), (ii), (iia)."""
    lead, parts, order, at = [], [], None, 0
    for p in ps:
        c = label(p, r"\(([a-z]{1,4})\)")
        if order is None and c in ("a", "i"):
            order = ORDER["letters" if c == "a" else "roman"]
        next_one = order and at < len(order) and c == order[at]
        inserted = parts and c and c[:-1] == parts[-1][0].rstrip("a") and c[-1] == "a"  # (aa) after (a), (iia) after (ii)
        if order is ORDER["letters"]:
            inserted = parts and c in (parts[-1][0] + "a",)
        if next_one or inserted:
            parts.append([c, p])
            at += bool(next_one)
        elif parts:
            parts[-1].append(p)
        else:
            lead.append(p)
    return lead, parts


def pieces(paras: list[str]) -> list[tuple[str, str]]:
    """[(numbering, text)], one per sub-section, or one per clause where a sub-section is long or lists conditions."""
    blocks: list[tuple[str, list[str]]] = []
    for p in paras:
        n = label(p, r"\((\d+[A-Z]{0,2})\)")
        if n or not blocks:
            blocks.append((f"({n})" if n else "", [p]))
        else:
            blocks[-1][1].append(p)
    out = []
    for num, ps in blocks:
        if len(" ".join(ps)) <= LONG and num != "(2)":
            out.append((num, " ".join(ps)))
            continue
        lead, parts = clauses(ps)
        if len(parts) < 2:
            out.append((num, " ".join(ps)))
            continue
        # Provisos and explanations after the last clause belong to the whole sub-section.
        last = parts[-1]
        cut = next((i for i, p in enumerate(last) if i > 1 and p.startswith(("Provided", "Explanation"))), len(last))
        tail, last[cut:] = last[cut:], []
        out += [(f"{num}({c})", " … ".join([" ".join(lead), " ".join(body)])) for c, *body in parts]
        groups: list[str] = []
        for p in tail:
            if p.startswith(("Provided", "Explanation")):
                groups.append(p)
            else:
                groups[-1] += " " + p
        n = 0
        for g in groups:
            if g.startswith("Provided"):
                out.append((f"{num}, {NTH[n]} proviso", g))
                n += 1
            else:
                out.append((f"{num}, {re.match(r'Explanation(?: [0-9]+)?', g)[0]}", g))
    return [(n, t) for n, t in out if len(t) > 12]  # an omitted sub-section leaves only its number


def main() -> None:
    out = []
    for page in json.loads(Path(sys.argv[1]).read_text(encoding="utf-8")):
        kind, no = re.search(r"/(section|rule)(\d+[a-z]?)_", page["url"]).groups()
        text = clean(page["text"])
        text = re.sub(rf"^\W*(?:{kind} {no}\..*?\n\n)(?=\W*{kind} {no}\.)", "", text, flags=re.I | re.S)  # heading printed twice
        m = re.match(rf"\W*{kind} {no}\.\s*(.+?)\s*(?:\.\s*)?[-*–]*\s*\n+(.*)", text, re.I | re.S)
        assert m, (kind, no, text[:120])
        title = m[1].strip(" .-*")
        if kind == "section" and no == "41":  # the page prints heading and text without a break
            title = "Availment of input tax credit"
        paras = [p.strip() for p in m[2].split("\n\n") if p.strip()]
        no = no.upper()
        law = "CGST Act 2017" if kind == "section" else "CGST Rules 2017"
        cut = pieces(paras)
        words, kept = " ".join(paras).split(), " ".join(t for _, t in cut).split()
        lost = [w for w in set(words) if words.count(w) > kept.count(w) and not re.fullmatch(r"\(\d+\)", w)]
        assert not lost, (kind, no, lost)
        for num, body in cut:
            out.append({"id": f"{'S' if kind == 'section' else 'Rule'} {no}{num}", "kind": "law", "title": title,
                        "text": body, "source": f"{law}, {kind.capitalize()} {no}{num}", "url": page["url"]})  # fmt: skip
    ids = [x["id"] for x in out]
    assert len(ids) == len(set(ids)), [i for i in ids if ids.count(i) > 1]
    Path("itc/law.json").write_text(json.dumps({"fetched": FETCHED, "passages": out}, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    print(len(out), "passages")


if __name__ == "__main__":
    main()
