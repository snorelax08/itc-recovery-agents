import asyncio
import json
import time

import pytest
from conftest import Scripted, oracle
from fastapi.testclient import TestClient

from itc.api import create_app
from itc.demo import import_recorded
from itc.loader import load
from itc.mcp_server import create_server
from itc.runner import process, start


class Fake(Scripted):
    model = "scripted"


@pytest.fixture
def client(dev, store, tmp_path, monkeypatch):
    ds, _, root = dev
    monkeypatch.setattr("itc.api.import_all", lambda s: None)
    with TestClient(create_app(store, Fake(oracle(ds)), str(tmp_path / "up"))) as c:
        yield c, root / "in"


def send(c, folder, mode, skip=()):
    files = [("files", (p.name, p.read_bytes())) for p in folder.iterdir() if p.name not in skip]
    return c.post(f"/api/runs?mode={mode}", files=files)


def wait(c, run_id):
    for _ in range(300):
        r = c.get(f"/api/runs/{run_id}").json()
        if r["status"] != "running":
            return r
        time.sleep(0.05)
    raise AssertionError("run did not finish")


@pytest.mark.parametrize("mode", ["rules", "single", "supervisor"])
def test_upload_to_approval(client, mode):
    c, folder = client
    run = wait(c, send(c, folder, mode).json()["id"])
    assert run["status"] == "done"
    case = next(x for x in run["cases"] if x["draft_status"] == "waiting")
    url = f"/api/runs/{run['id']}/cases/{case['id']}"
    detail = c.get(url).json()
    assert detail["records"][0]["id"] == detail["data"]["subject_id"] and detail["steps"] and detail["rules"]
    r = c.post(f"{url}/decision", json={"decision": "approved", "text": detail["draft"] + " Thanks"})
    assert r.json() == {"ok": True, "sent": False}
    after = c.get(url).json()
    assert after["draft_status"] == "approved" and after["decisions"][0]["text"].endswith("Thanks")


def test_reply_from_the_page(client):
    c, folder = client
    run = wait(c, send(c, folder, "rules").json()["id"])
    case = next(x for x in run["cases"] if x["cause"] == "INSUFFICIENT_EVIDENCE")
    url = f"/api/runs/{run['id']}/cases/{case['id']}"
    assert c.post(f"{url}/reply", json={"text": " "}).status_code == 422
    assert c.post(f"{url}/reply", json={"text": "x", "author": "boss"}).status_code == 422
    assert c.post(f"{url}/reply", json={"text": "Our return shows the wrong value. We will amend it."}).json() == {"ok": True}
    wait(c, run["id"])
    after = c.get(url).json()
    assert any("wrong value" in r.get("text", "") for r in after["records"]) and after["steps"][-1]["kind"] == "finding"
    settled = next(x for x in run["cases"] if x["cause"] == "SUPPLIER_NOT_FILED")
    assert c.post(f"/api/runs/{run['id']}/cases/{settled['id']}/reply", json={"text": "x"}).status_code == 409
    law = c.get(f"/api/runs/{run['id']}/cases/{settled['id']}").json()["law"]
    assert law["source"] == "CGST Act 2017, Section 37(1)" and law["text"] and law["fetched"]
    assert "Section 37(1)" in c.get(f"/api/runs/{run['id']}/export.csv").text


def test_upload_errors_are_clear(client):
    c, folder = client
    r = send(c, folder, "rules", skip=("gstr2b.json",))
    assert r.status_code == 422 and "gstr2b.json" in r.json()["detail"]
    r = c.post("/api/runs", files=[("files", ("purchase_register.csv", b"a")), ("files", ("gstr2b.json", b"{}"))])
    assert r.status_code == 422 and "layout" in r.json()["detail"]


def test_ai_modes_need_a_model(store, monkeypatch, dev):
    monkeypatch.setattr("itc.api.import_all", lambda s: None)
    monkeypatch.delenv("LLM_BASE_URL", raising=False)
    with TestClient(create_app(store)) as c:
        assert send(c, dev[2] / "in", "single").status_code == 409


def test_unfinished_run_resumes_on_startup(dev, store, monkeypatch):
    ds, _, root = dev
    monkeypatch.setattr("itc.api.import_all", lambda s: None)
    run = start(store, str(root / "in"), "single")  # recorded as running, but no worker exists
    with TestClient(create_app(store, Fake(oracle(ds)))) as c:
        assert wait(c, run)["status"] == "done"


def test_export_neutralises_formulas(client, store):
    c, folder = client
    run = wait(c, send(c, folder, "rules").json()["id"])
    case = next(x for x in run["cases"] if x["draft_status"] == "waiting")
    c.post(f"/api/runs/{run['id']}/cases/{case['id']}/decision", json={"decision": "approved", "text": "=HYPERLINK(1)"})
    assert "'=HYPERLINK(1)" in c.get(f"/api/runs/{run['id']}/export.csv").text


def test_recorded_run_loads_once(dev, store, tmp_path):
    ds, _, root = dev
    run = start(store, str(root / "in"), "single", "m")
    process(store, run, Scripted(oracle(ds)))
    doc = {"mode": "single", "model": "m", "cases": [{**c, "steps": store.steps(run, c["id"])} for c in store.cases(run)
                                                     if not c["data"]["rule_confident"]]}  # fmt: skip
    p = tmp_path / "rec.json"
    p.write_text(json.dumps(doc))
    new = import_recorded(store, p, root / "in")
    assert {c["id"]: c["cause"] for c in store.cases(new)} == {c["id"]: c["cause"] for c in store.cases(run)}
    assert import_recorded(store, p, root / "in") is None


def test_mcp_tools(dev):
    from mcp import Client

    async def go():
        async with Client(create_server(str(dev[2] / "in"))) as c:
            names = {t.name for t in (await c.list_tools()).tools}
            assert {"list_cases", "search_gstr2b", "find_gst_rule"} <= names
            first = (await c.call_tool("list_cases", {"limit": 1})).structured_content["result"][0]
            filed = await c.call_tool("get_filing_status", {"case_id": first["case_id"]})
            assert "cut_off" in str(filed.content)
            rule = await c.call_tool("find_gst_rule", {"question": "invoice pending in IMS"})
            assert "https://" in str(rule.content)

    asyncio.run(go())
    assert load(dev[2] / "in")
