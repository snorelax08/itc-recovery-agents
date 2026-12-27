"""Does the law search return the right passage? Compares keyword, embedding and merged search.

Several passages can be right. The word dictionary in itc/rules.py was written after seeing results on QUESTIONS,
so FRESH holds questions written after it and before running them. FRESH is the fair number.
"""

import json
import os
from pathlib import Path

from itc.llm import LLM
from itc.rules import LIBRARY, PASSAGE, embedding_rank, keyword_rank, merged_rank

QUESTIONS = [
    # what the Act and Rules say
    ("Can I claim credit if my vendor never uploaded the bill?", ["Rule 36(4)", "S 16(2)(aa)"]),
    ("Is holding the tax invoice a condition for taking credit?", ["S 16(2)(a)", "Rule 36(1)"]),
    ("Do I need to have received the goods before claiming?", ["S 16(2)(b)"]),
    ("What if the supplier did not pay the tax to the government?", ["S 16(2)(c)", "S 41(2)", "Rule 37A"]),
    ("What is the last date to claim credit on an old invoice?", ["S 16(4)"]),
    ("We have not paid the vendor for more than 180 days. What happens to the credit?", ["S 16(2), second proviso", "Rule 37(1)"]),
    ("Can we take the credit back after finally paying the supplier?", ["Rule 37(2)", "S 16(2), third proviso", "Rule 37(4)"]),
    ("Supplier filed GSTR-1 but never filed GSTR-3B. Must we reverse?", ["Rule 37A"]),
    ("By which day of the month must a seller report its sales?", ["S 37(1)"]),
    ("How does a seller correct a mistake in sales already reported?", ["S 37(3)"]),
    ("Until when can a wrong invoice be rectified?", ["S 37(3)"]),
    ("Which supplier filings go into GSTR-2B for a month?", ["Rule 60(7)(i)", "Rule 60(7)(ii)"]),
    ("Do amendments made through GSTR-1A reach my GSTR-2B?", ["Rule 60(7)(iia)"]),
    ("When is GSTR-2B made available each month?", ["Rule 60(8)", "Guide 02"]),
    ("When can a supplier issue a credit note?", ["S 34(1)"]),
    ("Where must a credit note be declared?", ["S 34(2)"]),
    ("When is a debit note needed?", ["S 34(3)"]),
    ("Must a credit note mention the original invoice number?", ["Rule 53(1A)(g)"]),
    ("Must an invoice number be unique in a year?", ["Rule 46(b)"]),
    ("Does a bill have to show the buyer's GSTIN?", ["Rule 46(d)", "Rule 36(2)"]),
    ("Is credit allowed if some details are missing on the invoice?", ["Rule 36(2)"]),
    ("Can we claim GST on food and catering?", ["S 17(5)(b)"]),
    ("Is credit blocked on cars?", ["S 17(5)(a)"]),
    ("Can I claim tax on gifts given to customers?", ["S 17(5)(h)"]),
    ("Is there credit on works contract services for a building?", ["S 17(5)(c)", "S 17(5)(d)"]),
    # what only the portal's guidance covers
    ("I changed my mind about an invoice after the 14th, what now?", ["Guide 03"]),
    ("We did nothing on a record. Is it treated as approved?", ["Guide 04"]),
    ("We parked an invoice as pending, why is it missing from 2B?", ["Guide 05"]),
    ("We rejected a bill. Will its credit reach GSTR-3B?", ["Guide 06"]),
    ("The seller changed the draft invoice after I approved it. Does my approval stand?", ["Guide 08"]),
    ("My statement was not generated this month. Did I miss last month's return?", ["Guide 09"]),
    ("Do QRMP taxpayers get a statement in the first month?", ["Guide 10"]),
    ("Can I accept a reverse charge bill in IMS?", ["Guide 12"]),
    ("What is changing from April 2027?", ["Guide 13"]),
]

FRESH = [
    ("Supplier forgot to put our invoice in his return. Can we still take ITC?", ["Rule 36(4)", "S 16(2)(aa)"]),
    ("Which document proves we can take the credit?", ["Rule 36(1)", "S 16(2)(a)"]),
    ("Goods came in three trucks on one invoice. When do we take credit?", ["S 16(2), first proviso"]),
    ("Do I have to file my own return to get credit?", ["S 16(2)(d)"]),
    ("Our vendor has not deposited the GST he collected. Do we lose the credit?", ["S 16(2)(c)", "S 41(2)", "Rule 37A"]),
    ("Is there a time limit in November for claiming last year's credit?", ["S 16(4)"]),
    ("Depreciation was claimed on the tax part of a machine. Is credit allowed?", ["S 16(3)"]),
    ("Can the seller edit details of supplies after the November deadline?", ["S 37(3)"]),
    ("Seller skipped the previous month's GSTR-1. Can he file this month's?", ["S 37(4)"]),
    ("Goods were returned by us. What should the supplier issue?", ["S 34(1)"]),
    ("The invoice charged too little tax. Which document corrects that?", ["S 34(3)"]),
    ("What must be printed on a credit note?", ["Rule 53(1A)(a)", "Rule 53(1A)(b)", "Rule 53(1A)(c)", "Rule 53(1A)(d)", "Rule 53(1A)(e)",
                                               "Rule 53(1A)(f)", "Rule 53(1A)(g)", "Rule 53(1A)(h)", "Rule 53(1A)(i)"]),
    ("How long can an invoice number be?", ["Rule 46(b)"]),
    ("Does the taxable value have to be after discount on the invoice?", ["Rule 46(k)"]),
    ("Is club membership eligible for credit?", ["S 17(5)(b)"]),
    ("Stock was stolen. Can we keep the credit on it?", ["S 17(5)(h)"]),
    ("Quarterly supplier used the IFF. Will it be in my GSTR-2B?", ["Rule 60(7)(ii)", "Rule 36(4)"]),
    ("Can the credit be taken when tax was paid because of fraud?", ["Rule 36(3)"]),
    ("How long may we keep an invoice on hold in IMS?", ["Guide 05"]),
    ("I accepted an invoice after GSTR-2B came out. Do I need to recompute?", ["Guide 03"]),
]  # fmt: skip


def measure(rank, questions) -> dict:
    places = [min(r.index(i) for i in ok) for r, ok in ((rank(q), ok) for q, ok in questions)]
    return {"questions": len(questions), **{f"hit_at_{k}": sum(p < k for p in places) for k in (1, 3, 5)},
            "not_in_top_5": [q for (q, _), p in zip(questions, places, strict=True) if p >= 5]}  # fmt: skip


def main() -> None:
    assert all(i in PASSAGE for _, ok in QUESTIONS + FRESH for i in ok)
    llm = LLM.from_env()
    ways = {"keyword": keyword_rank}
    if llm:
        for m in os.environ["EMBED_MODELS"].split():

            def embed(texts, m=m):
                return [d.embedding for d in llm.client.embeddings.create(model=m, input=texts).data]

            ways[f"embedding {m}"] = lambda q, m=m, e=embed: embedding_rank(q, e, m)
            ways[f"merged {m}"] = lambda q, m=m, e=embed: merged_rank(q, e, m)
    out: dict = {"passages": len(LIBRARY)}
    for name, rank in ways.items():
        out[name] = {"first_set": measure(rank, QUESTIONS), "fresh_set": measure(rank, FRESH)}
    Path("results").mkdir(exist_ok=True)
    Path("results/retrieval.json").write_text(json.dumps(out, indent=1) + "\n")
    print(json.dumps(out))


if __name__ == "__main__":
    main()
