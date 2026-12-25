"""Explains the supervisor result: did the second opinion and the supervisor's rulings help or hurt?

  python -m eval.why results/raw   (reads the test split)
"""

import json
import sys
from collections import Counter
from pathlib import Path

from eval.score import truth_for


def main() -> None:
    _, key = truth_for("test")
    out: Counter = Counter()
    drafts: Counter = Counter()
    for f in sorted(Path(sys.argv[1]).glob("test-*.json")):
        d = json.loads(f.read_text(encoding="utf-8"))
        for c in d["cases"]:
            for s in c["steps"]:
                if s["kind"] == "message":
                    drafts[f"{d['mode']}: " + ("replaced by template" if s["payload"]["replaced_by_template"] else "used as written")] += 1
            if d["mode"] != "supervisor":
                continue
            truth = key[c["data"]["subject_id"]]["cause"]
            findings = [s["payload"]["cause"] for s in c["steps"] if s["kind"] == "finding"]
            opinion = [s for s in c["steps"] if s["actor"] == "evidence checker"]
            if not opinion:
                out["never reached the checker (evidence check failed)"] += 1
                continue
            before, after = findings[-1] == truth, c["cause"] == truth
            out[f"first answer {'right' if before else 'wrong'}"] += 1
            out[f"second opinion {opinion[0]['kind']}"] += 1
            if before != after:
                out["ruling fixed a wrong answer" if after else "ruling spoiled a right answer"] += 1
    print(json.dumps({"supervisor": dict(sorted(out.items())), "drafts": dict(sorted(drafts.items()))}, indent=1))
    Path("results/why.json").write_text(json.dumps({"supervisor": dict(sorted(out.items())), "drafts": dict(sorted(drafts.items()))}, indent=1) + "\n")


if __name__ == "__main__":
    main()
