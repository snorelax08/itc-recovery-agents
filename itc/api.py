"""Web API and page. Approving a message saves the decision. Nothing is ever sent."""

from __future__ import annotations

import csv
import io
import logging
import threading
import uuid
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, UploadFile
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .demo import SAMPLE, import_all
from .domain import CAUSES, Cause, Filing, Note
from .llm import LLM
from .loader import FILES, REQUIRED, InputError
from .rules import BY_ID, FETCHED, PASSAGE
from .runner import MODES, dataset, process, start, unfinished_runs
from .store import Store

WEB = Path(__file__).resolve().parent.parent / "web"
MAX_BYTES = 10 * 1024 * 1024
log = logging.getLogger("itc")


class Decision(BaseModel):
    decision: str = Field(pattern="^(approved|rejected)$")
    text: str = Field(max_length=4000)
    by: str = Field(default="reviewer", max_length=80)


class Answer(BaseModel):
    text: str = Field(min_length=1, max_length=2000)
    author: str = Field(default="supplier", pattern="^(supplier|our accounts team)$")


def create_app(store: Store | None = None, llm: LLM | None = None, uploads: str = "var/uploads") -> FastAPI:
    store = store or Store()
    llm = llm or LLM.from_env()
    busy: set[str] = set()
    lock = threading.Lock()

    def work(run_id: str) -> None:
        with lock:
            if run_id in busy:
                return
            busy.add(run_id)
        try:
            process(store, run_id, llm)
        except Exception:
            log.exception("run %s stopped", run_id)
            store.set_run(run_id, status="stopped")
        finally:
            busy.discard(run_id)

    def go(run_id: str) -> None:
        threading.Thread(target=work, args=(run_id,), daemon=True).start()

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        import_all(store)
        for run_id in unfinished_runs(store):  # the process died mid-run last time
            log.info("resuming run %s", run_id)
            go(run_id)
        yield

    app = FastAPI(title="ITC Recovery", lifespan=lifespan)
    app.state.store = store

    def need_run(run_id: str) -> dict:
        run = store.run(run_id)
        if not run:
            raise HTTPException(404, "No such run.")
        return run

    def begin(folder: str, mode: str) -> dict:
        if mode not in MODES:
            raise HTTPException(422, f"Choose one of: {', '.join(MODES)}.")
        if mode != "rules" and llm is None:
            raise HTTPException(409, "No model is connected. Set LLM_BASE_URL, or use rules only.")
        try:
            run_id = start(store, folder, mode, llm.model if llm and mode != "rules" else "")
        except InputError as e:
            raise HTTPException(422, str(e)) from e
        go(run_id)
        return {"id": run_id}

    @app.get("/api/health")
    def health():
        return {"ok": True, "model": llm.model if llm else None}

    @app.get("/api/runs")
    def list_runs():
        return store.runs()

    @app.post("/api/runs", status_code=201)
    async def upload(files: list[UploadFile], mode: str = "rules"):
        names = {f.filename for f in files}
        if not set(REQUIRED) <= names:
            raise HTTPException(422, f"Please include {' and '.join(REQUIRED)}.")
        folder = Path(uploads) / uuid.uuid4().hex
        folder.mkdir(parents=True)
        for f in files:
            if f.filename not in FILES:
                raise HTTPException(422, f"Unexpected file {f.filename}. Expected: {', '.join(FILES)}.")
            body = await f.read(MAX_BYTES + 1)
            if len(body) > MAX_BYTES:
                raise HTTPException(413, f"{f.filename} is larger than 10 MB.")
            (folder / f.filename).write_bytes(body)
        return begin(str(folder), mode)

    @app.post("/api/runs/sample", status_code=201)
    def sample(mode: str = "rules"):
        return begin(str(SAMPLE), mode)

    @app.post("/api/runs/{run_id}/resume")
    def resume(run_id: str):
        run = need_run(run_id)
        if run["status"] not in ("stopped", "running"):
            raise HTTPException(409, "This run is already finished.")
        go(run_id)
        return {"ok": True}

    @app.get("/api/runs/{run_id}")
    def get_run(run_id: str):
        run = need_run(run_id)
        rows = [{"id": c["id"], "supplier": c["data"]["supplier_name"], "summary": c["data"]["summary"],
                 **{k: c[k] for k in ("status", "answered_by", "cause", "owner", "rupees", "draft_status", "calls", "seconds")}}
                for c in store.cases(run_id)]  # fmt: skip
        return {**run, "cases": rows, "causes": {c.value: vars(i) for c, i in CAUSES.items()}}

    @app.get("/api/runs/{run_id}/cases/{case_id}")
    def get_case(run_id: str, case_id: str):
        run = need_run(run_id)
        case = store.case(run_id, case_id)
        if not case:
            raise HTTPException(404, "No such case.")
        ds = dataset(store, run)
        cited = (case["finding"] or {}).get("evidence_ids") or []
        ids = dict.fromkeys([case["data"]["subject_id"], *case["data"]["related"], *cited, *case["data"]["note_ids"]])
        records = []
        for i in ids:
            r = ds.index.get(i)
            if isinstance(r, Filing | Note):
                records.append({**vars(r), "source": "filing" if isinstance(r, Filing) else "note", "cited": i in cited})
            elif r:
                records.append({**r.brief(), "igst": r.igst, "cgst": r.cgst, "sgst": r.sgst, "cited": i in cited})
        rules = [BY_ID[i] for i in (case["finding"] or {}).get("rules", [])]
        law = (case["finding"] or {}).get("law")
        law = {**PASSAGE[law["id"]], **law, "fetched": FETCHED} if law else None
        info = vars(CAUSES[Cause(case["cause"])]) if case["cause"] else None
        return {**case, "records": records, "steps": store.steps(run_id, case_id), "rules": rules, "law": law, "info": info,
                "cutoff": ds.cutoff, "decisions": [d for d in store.decisions(run_id) if d["case_id"] == case_id]}  # fmt: skip

    @app.post("/api/runs/{run_id}/cases/{case_id}/decision")
    def decide(run_id: str, case_id: str, d: Decision):
        need_run(run_id)
        case = store.case(run_id, case_id)
        if not case or not case["draft"]:
            raise HTTPException(409, "There is no message to decide on.")
        if d.decision == "approved" and not d.text.strip():
            raise HTTPException(422, "The message is empty.")
        store.decide(run_id, case_id, d.decision, d.text, d.by)
        return {"ok": True, "sent": False}

    @app.post("/api/runs/{run_id}/cases/{case_id}/reply")
    def answer(run_id: str, case_id: str, a: Answer):
        """Files a reply that came in by mail or phone, and looks at the case again."""
        run = need_run(run_id)
        case = store.case(run_id, case_id)
        if not case or case["cause"] != Cause.INSUFFICIENT_EVIDENCE:
            raise HTTPException(409, "This invoice is not waiting for an answer.")
        if run["status"] == "recorded":
            raise HTTPException(409, "This is a saved test run. Check your own files, or the sample files, to use replies.")
        if run["status"] != "done":
            raise HTTPException(409, "Wait until this run has finished, then add the reply.")
        if run["mode"] != "rules" and llm is None:
            raise HTTPException(409, "No model is connected, so the agent cannot read the reply.")
        if not a.text.strip():
            raise HTTPException(422, "The reply is empty.")
        store.reply(run_id, case_id, case["data"]["supplier_gstin"], a.author, a.text.strip())
        go(run_id)
        return {"ok": True}

    @app.get("/api/runs/{run_id}/export.csv")
    def export(run_id: str):
        need_run(run_id)
        out = io.StringIO()
        w = csv.writer(out)
        w.writerow(["case", "supplier", "cause", "who_acts", "tax_credit_affected", "evidence", "legal_basis", "message_status", "message"])

        def safe(v):  # stop spreadsheet programs from running text as a formula
            s = "" if v is None else str(v)
            return "'" + s if s[:1] in "=+-@\t\r" else s

        def basis(c):
            law = (c["finding"] or {}).get("law")
            return PASSAGE[law["id"]]["source"] if law else ""

        for c in store.cases(run_id):
            w.writerow([safe(x) for x in (
                c["id"], c["data"]["supplier_name"], c["cause"], c["owner"], c["rupees"],
                " ".join((c["finding"] or {}).get("evidence_ids") or []),
                basis(c), c["draft_status"], c["draft"])])  # fmt: skip
        return Response(out.getvalue(), media_type="text/csv",
                        headers={"Content-Disposition": f'attachment; filename="run-{run_id}.csv"'})  # fmt: skip

    @app.get("/")
    def page():
        return FileResponse(WEB / "index.html")

    app.mount("/static", StaticFiles(directory=WEB), name="static")
    return app
