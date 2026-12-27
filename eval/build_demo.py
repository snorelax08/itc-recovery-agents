"""Turns a finished evaluation run into (1) a recorded run the app loads and (2) one static page anyone can open.

  python -m eval.build_demo results/raw --mode supervisor --repeat 1
"""

import argparse
import base64
import json
import re
import tempfile
from pathlib import Path

from fastapi.testclient import TestClient

from itc.agents import message_problem, reported_row, template_message
from itc.api import create_app
from itc.demo import RECORDED, SAMPLE
from itc.loader import load
from itc.matcher import reconcile
from itc.store import Store

WEB = Path("web")

BRIDGE = """
window.SNAPSHOT = async (path, opts) => {
  const p = path.split("?")[0], m = p.match(/^\\/runs\\/([^/]+)(?:\\/cases\\/([^/]+)(\\/decision)?)?$/);
  if (p === "/health") return { ok: true, model: null };
  if (p === "/runs" && !opts) return Object.values(SNAPSHOT_DATA).map((d) => d.run);
  const d = m && SNAPSHOT_DATA[m[1]];
  if (d && m[3]) {
    const b = JSON.parse(opts.body), x = d.details[m[2]];
    x.draft_status = b.decision; x.draft = b.text;
    d.run.cases.find((r) => r.id === m[2]).draft_status = b.decision;
    return { ok: true };
  }
  if (d && m[2]) return d.details[m[2]];
  if (d) return d.run;
  throw new Error("This is a saved copy of two test runs. Install the app to check your own files.");
};
"""


def recheck(cases: list[dict]) -> None:
    """Puts recorded messages through today's message check, so the demo shows what the app would show now."""
    ds = load(SAMPLE)
    by_id = {c.id: c for c in reconcile(ds).cases}
    for c in cases:
        theirs = reported_row(ds, c["finding"])
        if not (c["draft"] and theirs):
            continue
        step = next(s for s in c["steps"] if s["kind"] == "message")
        old = step["payload"]["replaced_by_template"]
        # Only the newer check is applied here; the older ones already ran when the answer was recorded.
        problem = old or message_problem(ds, by_id[c["id"]], c["draft"], c["draft"], theirs)
        if problem:
            c["draft"] = template_message(ds, by_id[c["id"]], c["cause"], theirs)
            step["payload"] = {**step["payload"], "text": c["draft"], "replaced_by_template": problem}
            print(c["id"], problem)


def record(raw: str, mode: str, repeat: int) -> None:
    cases, model = [], None
    for f in sorted(Path(raw).glob(f"test-{mode}-r{repeat}-*.json")):
        d = json.loads(f.read_text(encoding="utf-8"))
        model = d["model"]
        cases += d["cases"]
    assert cases, f"no saved answers for {mode}"
    recheck(cases)
    keep = ("id", "cause", "finding", "calls", "tokens", "seconds", "draft", "steps")
    step = ("seq", "actor", "kind", "payload", "tokens", "seconds")
    slim = [{**{k: c[k] for k in keep}, "steps": [{k: s[k] for k in step} for s in c["steps"]]} for c in cases]
    path = next(p for p in RECORDED if mode in p.name)
    path.write_text(json.dumps({"mode": mode, "model": model, "repeat": repeat, "cases": slim}, ensure_ascii=False) + "\n",
                    encoding="utf-8")  # fmt: skip


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("raw")
    p.add_argument("--repeat", type=int, default=1)
    p.add_argument("--out", default="docs/index.html")
    a = p.parse_args()
    for mode in ("single", "supervisor"):
        record(a.raw, mode, a.repeat)

    runs = {}
    with tempfile.TemporaryDirectory() as tmp, TestClient(create_app(Store(f"sqlite:///{tmp}/demo.sqlite"))) as c:
        for meta in sorted((r for r in c.get("/api/runs").json() if r["status"] == "recorded"), key=lambda r: r["mode"]):
            run = c.get(f"/api/runs/{meta['id']}").json()
            details = {}
            for x in run["cases"]:
                d = c.get(f"/api/runs/{meta['id']}/cases/{x['id']}").json()
                for s in d["steps"]:  # the page shows which tools ran, not their raw output
                    if s["kind"] == "results":
                        s["payload"] = {"results": [{"tool": r["tool"]} for r in s["payload"]["results"]]}
                details[x["id"]] = d
            runs[meta["id"]] = {"run": run, "details": details}
    data = json.dumps(runs, ensure_ascii=False).replace("</", "<\\/")
    css = (WEB / "style.css").read_text()
    css = re.sub(r"url\(fonts/([^)]+)\)", lambda m: "url(data:font/woff2;base64,"
                 + base64.b64encode((WEB / "fonts" / m[1]).read_bytes()).decode() + ")", css)  # fmt: skip
    html = (WEB / "index.html").read_text()
    html = html.replace('<link rel="stylesheet" href="/static/style.css">', f"<style>{css}</style>")
    js = (WEB / "app.js").read_text()
    html = html.replace('<script src="/static/app.js"></script>',
                        f"<script>const SNAPSHOT_DATA = {data};{BRIDGE}{js}</script>")  # fmt: skip
    Path(a.out).write_text(html, encoding="utf-8")
    print(a.out, round(len(html) / 1024), "KB")


if __name__ == "__main__":
    main()
