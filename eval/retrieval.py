"""Does the rule search return the right rule? Compares keyword, embedding and merged search."""

import json
from pathlib import Path

from itc.llm import LLM
from itc.rules import embedding_rank, keyword_rank, merged_rank

QUESTIONS = [
    ("Can I claim credit if my vendor never uploaded the bill?", "R01"),
    ("Is a paper invoice enough to take ITC?", "R01"),
    ("On what date does the monthly credit statement come out?", "R02"),
    ("Vendor filed on the 18th, where will the invoice show up?", "R02"),
    ("I changed my mind about an invoice after the 14th, what now?", "R03"),
    ("Do I need to regenerate the statement after I accept something?", "R03"),
    ("What happens if we ignore an invoice in the management system?", "R04"),
    ("We did nothing on a record. Is it treated as approved?", "R04"),
    ("We parked an invoice as pending, why is it missing from 2B?", "R05"),
    ("How long can a record stay on hold?", "R05"),
    ("We rejected a bill. Will its credit reach GSTR-3B?", "R06"),
    ("Where do rejected invoices appear?", "R06"),
    ("How can a supplier fix a wrong amount after submitting the return?", "R07"),
    ("Supplier missed a bill in the filed return. How to add it?", "R07"),
    ("The seller changed the draft invoice after I approved it. Does my approval stand?", "R08"),
    ("Action got wiped after the supplier modified the invoice", "R08"),
    ("My statement was not generated this month. Did I miss last month's return?", "R09"),
    ("We have a pending GSTR-3B from October, will we get the November statement?", "R09"),
    ("We file every three months. When is our statement ready?", "R10"),
    ("Do QRMP taxpayers get a statement in the first month?", "R10"),
    ("Why is an invoice under 'ITC not available'?", "R11"),
    ("Place of supply makes the credit ineligible. Does it go to IMS?", "R11"),
    ("Can I accept a reverse charge bill in IMS?", "R12"),
    ("Where do RCM invoices show?", "R12"),
    ("Will the credit in 3B be locked to 2B next financial year?", "R13"),
    ("What is changing from April 2027?", "R13"),
    ("Original bill is in October and the amended one in November. Which first?", "R14"),
    ("Amendment shows in a later month than the original invoice", "R14"),
]


def main() -> None:
    llm = LLM.from_env()
    ways = {"keyword": keyword_rank}
    if llm:
        ways["embedding"] = lambda q: embedding_rank(q, llm.embed)
        ways["merged"] = lambda q: merged_rank(q, llm.embed)
    out = {"questions": len(QUESTIONS)}
    for name, rank in ways.items():
        places = [rank(q).index(want) for q, want in QUESTIONS]
        out[name] = {f"hit_at_{k}": sum(p < k for p in places) for k in (1, 2, 3)}
    Path("results").mkdir(exist_ok=True)
    Path("results/retrieval.json").write_text(json.dumps(out, indent=1) + "\n")
    print(json.dumps(out))


if __name__ == "__main__":
    main()
