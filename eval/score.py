"""Scores saved answers against the answer key and writes results/<split>.json and .md.

  python -m eval.score --split test results/raw
"""

import argparse
import json
import random
import statistics as st
import tempfile
from collections import Counter, defaultdict
from pathlib import Path

from eval.datagen import CLEAN, generate
from eval.evaluate import SEEDS
from itc.domain import CAUSES, Cause
from itc.loader import load
from itc.matcher import Case, owner, reconcile, rupees_at_stake
from itc.rules import SUPPORTS, keyword_rank

ABSTAIN = Cause.INSUFFICIENT_EVIDENCE.value


def truth_for(split: str):
    tmp = Path(tempfile.mkdtemp())
    generate(split, SEEDS[split], tmp / "in", tmp / "key.json")
    return load(tmp / "in"), json.loads((tmp / "key.json").read_text())["cases"]


def interval(hits: list[int], rounds: int = 4000) -> list[float]:
    """95% bootstrap interval over cases."""
    rng = random.Random(0)
    n = len(hits)
    means = sorted(sum(rng.choices(hits, k=n)) / n for _ in range(rounds))
    return [round(100 * means[int(rounds * q)], 1) for q in (0.025, 0.975)]


def measure(answers: dict[str, dict], key: dict, ids: list[str]) -> dict:
    """ids are subject rows; answers[id] has cause, draft, calls, tokens, seconds."""
    right = [int(answers[i]["cause"] == key[i]["cause"]) for i in ids]
    wrong_sure = [i for i in ids if answers[i]["cause"] not in (key[i]["cause"], ABSTAIN)]
    to_supplier = [i for i in ids if owner(answers[i]["cause"]) == "supplier"]
    bad_messages = [i for i in to_supplier if owner(key[i]["cause"]) != "supplier"]
    should = [i for i in ids if owner(key[i]["cause"]) == "supplier"]
    real = [i for i in ids if key[i]["cause"] != Cause.NO_ISSUE]
    clean = [i for i in ids if key[i]["cause"] == Cause.NO_ISSUE]
    return {
        "cases": len(ids),
        "correct_cause_pct": round(100 * sum(right) / len(ids), 1),
        "correct_owner_pct": round(100 * sum(owner(answers[i]["cause"]) == owner(key[i]["cause"]) for i in ids) / len(ids), 1),
        "confident_but_wrong": len(wrong_sure),
        "sent_to_human": sum(answers[i]["cause"] == ABSTAIN for i in ids),
        "problems_found": sum(answers[i]["cause"] != Cause.NO_ISSUE for i in real), "problems_total": len(real),
        "false_alarms": sum(answers[i]["cause"] != Cause.NO_ISSUE for i in clean), "harmless_total": len(clean),
        "messages_drafted": len(to_supplier), "messages_to_wrong_party": len(bad_messages),
        "supplier_problems": len(should), "supplier_problems_messaged": sum(i in to_supplier for i in should),
        "calls_per_case": round(st.mean(answers[i]["calls"] or 0 for i in ids), 2),
        "tokens_per_case": round(st.mean(answers[i]["tokens"] or 0 for i in ids)),
        "seconds_per_case": round(st.mean(answers[i]["seconds"] or 0 for i in ids), 1),
        "right": right,
    }  # fmt: skip


def citations(runs: dict, mode: str) -> dict:
    """How the agent did at finding the law on its own, before code replaced any citation that did not fit."""
    steps = [(s["payload"], c["cause"]) for (m, _), ans in runs.items() if m == mode for c in ans.values()
             for s in c["steps"] if s["kind"] == "cited"]  # fmt: skip
    if not steps:
        return {}
    n = len(steps)
    first = sum(keyword_rank(CAUSES[Cause(cause)].meaning)[0] in SUPPORTS[Cause(cause)] for _, cause in steps)
    return {
        "conclusions": n, "worded_its_own_search_pct": round(100 * sum(p["own_query"] for p, _ in steps) / n, 1),
        "fitting_passage_was_found_pct": round(100 * sum(bool(set(p["found"]) & set(SUPPORTS[Cause(c)])) for p, c in steps) / n, 1),
        "agent_picked_a_fitting_passage_pct": round(100 * sum(p["fits"] for p, _ in steps) / n, 1),
        "without_an_agent_pct": round(100 * first / n, 1),
        "picks": Counter(f"{c}: {p['pick']}{'' if p['fits'] else ' (replaced)'}" for p, c in steps).most_common(20),
    }  # fmt: skip


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--split", choices=SEEDS, required=True)
    p.add_argument("raw")
    p.add_argument("--out", default="results")
    a = p.parse_args()
    ds, key = truth_for(a.split)
    result = reconcile(ds)
    unclear = [c.subject_id for c in result.cases if not c.rule_confident]
    sure = [c for c in result.cases if c.rule_confident]
    planted = {k for k in key if k.startswith("PR")}
    flagged_clean = [r.id for r in ds.books if r.id not in planted and r.id not in {x for x, _ in result.matched}]

    rules = {c.subject_id: {"cause": str(c.rule_cause), "calls": 0, "tokens": 0, "seconds": 0} for c in result.cases}
    runs: dict = defaultdict(dict)
    models, injected, unfinished = set(), Counter(), Counter()
    for f in sorted(Path(a.raw).rglob("*.json")):
        d = json.loads(f.read_text(encoding="utf-8"))
        if d.get("split") != a.split or d["mode"] == "rules":
            continue
        assert d["seed"] == SEEDS[a.split]
        models.add(d["model"])
        injected[d["mode"]] += d["tool_failures_injected"]
        for c in d["cases"]:
            if c["status"] != "done":
                unfinished[d["mode"]] += 1
            else:
                runs[(d["mode"], d["repeat"])][c["data"]["subject_id"]] = c
    assert len(models) <= 1, f"different models mixed: {models}"

    out = {
        "split": a.split, "seed": SEEDS[a.split], "model": next(iter(models), None),
        "invoices_in_books": len(ds.books), "clean_invoices": CLEAN[a.split],
        "matched_by_rules": len(result.matched), "clean_invoices_wrongly_flagged_by_matcher": len(flagged_clean),
        "exceptions": len(result.cases), "settled_by_rules_alone": len(sure),
        "settled_by_rules_correct": sum(str(c.rule_cause) == key[c.subject_id]["cause"] for c in sure),
        "unclear_cases": len(unclear), "unfinished": dict(unfinished), "tool_failures_injected": dict(injected),
        "versions": {},
    }  # fmt: skip
    base = measure(rules, key, unclear)
    base["interval"] = interval(base.pop("right"))
    out["versions"]["rules"] = {"runs": [base]}
    keep: dict = {}
    for mode in ("single", "supervisor"):
        reps = [(r, ans) for (m, r), ans in sorted(runs.items()) if m == mode]
        if not reps:
            continue
        rows, per_case = [], defaultdict(list)
        for r, ans in reps:
            missing = [i for i in unclear if i not in ans]
            assert not missing, f"{mode} repeat {r} is missing {len(missing)} cases"
            m = measure(ans, key, unclear)
            for i, h in zip(unclear, m.pop("right"), strict=True):
                per_case[i].append(h)
            rows.append({"repeat": r, **m})
        keep[mode] = per_case
        acc = [x["correct_cause_pct"] for x in rows]
        kinds = defaultdict(list)
        for i in unclear:
            kinds[key[i]["kind"]] += per_case[i]
        out["versions"][mode] = {
            "runs": rows,
            "correct_cause_mean": round(st.mean(acc), 1), "correct_cause_min": min(acc), "correct_cause_max": max(acc),
            "interval": interval([st.mean(v) for v in per_case.values()]),
            "same_answer_every_run_pct": round(100 * sum(
                len({ans[i]["cause"] for _, ans in reps}) == 1 for i in unclear) / len(unclear), 1),
            "by_kind_pct": {k: round(100 * st.mean(v)) for k, v in sorted(kinds.items())},
            "law": citations(runs, mode),
            "confusions": Counter(f"{key[i]['cause']} -> {ans[i]['cause']}" for _, ans in reps for i in unclear
                                  if ans[i]["cause"] != key[i]["cause"]).most_common(12),
        }  # fmt: skip
    rk = defaultdict(list)
    for i in unclear:
        rk[key[i]["kind"]].append(rules[i]["cause"] == key[i]["cause"])
    out["versions"]["rules"]["by_kind_pct"] = {k: round(100 * st.mean(v)) for k, v in sorted(rk.items())}

    def compare(x: dict, y: dict) -> dict:
        d = [st.mean(x[i]) - st.mean(y[i]) for i in unclear]
        return {"points": round(100 * st.mean(d), 1), "interval": interval(d)}

    rule_hits = {i: [int(rules[i]["cause"] == key[i]["cause"])] for i in unclear}
    out["differences"] = {f"{m} minus rules": compare(v, rule_hits) for m, v in keep.items()}
    if len(keep) == 2:
        out["differences"]["supervisor minus single"] = compare(keep["supervisor"], keep["single"])
    by_id = {c.subject_id: c for c in result.cases}
    out["rupees_in_exceptions"] = round(sum(
        rupees_at_stake(ds, Case(**by_id[i].to_dict()), key[i]["cause"]) for i in key), 2)  # fmt: skip
    assert all(k["cause"] in CAUSES for k in key.values())
    Path(a.out).mkdir(exist_ok=True)
    (Path(a.out) / f"{a.split}.json").write_text(json.dumps(out, indent=1) + "\n")

    lines = [f"# Results on the {a.split} split", "",
             f"{len(ds.books)} purchase entries, {len(result.cases)} exceptions. Rules settled {len(sure)} alone "
             f"({out['settled_by_rules_correct']} correct). The table covers the {len(unclear)} unclear ones. "
             f"Model: {out['model']}.", "",
             "| | Rules only | " + " | ".join(m.capitalize() for m in keep) + " |", "|---|---|" + "---|" * len(keep)]  # fmt: skip

    def line(label, field, fmt="{}"):
        cells = [fmt.format(base[field])]
        for m in keep:
            v = [r[field] for r in out["versions"][m]["runs"]]
            mean = round(st.mean(v), 1)
            cells.append(f"{fmt.format(mean)} ({fmt.format(min(v))} to {fmt.format(max(v))})")
        lines.append(f"| {label} | " + " | ".join(cells) + " |")

    line("Correct cause", "correct_cause_pct", "{}%")
    line("Correct side to act", "correct_owner_pct", "{}%")
    line("Confident but wrong", "confident_but_wrong")
    line("Sent to a person", "sent_to_human")
    line(f"Real problems kept open (of {base['problems_total']})", "problems_found")
    line(f"False alarms (of {base['harmless_total']} harmless)", "false_alarms")
    line("Messages aimed at the wrong party", "messages_to_wrong_party")
    line("Model calls per case", "calls_per_case")
    line("Tokens per case", "tokens_per_case")
    line("Model seconds per case", "seconds_per_case")
    lines += ["", "Brackets show the lowest and highest repeat.", ""]
    for m in keep:
        law = out["versions"][m]["law"]
        if law:
            lines.append(f"- {m}, citing the law: the search returned a fitting passage for {law['fitting_passage_was_found_pct']}% of "
                         f"{law['conclusions']} conclusions, and the agent picked one for {law['agent_picked_a_fitting_passage_pct']}%. "
                         f"Taking the first search result without an agent: {law['without_an_agent_pct']}%. Code replaced the rest.")  # fmt: skip
    for name, d in out["differences"].items():
        lines.append(f"- {name}: {d['points']:+} points on correct cause, 95% interval {d['interval'][0]} to {d['interval'][1]}")
    (Path(a.out) / f"{a.split}.md").write_text("\n".join(lines) + "\n")
    print("\n".join(lines))


if __name__ == "__main__":
    main()
