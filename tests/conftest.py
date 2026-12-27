import json

import pytest

from eval.datagen import generate
from itc.llm import Reply
from itc.loader import load
from itc.store import Store


@pytest.fixture
def dev(tmp_path):
    generate("dev", 7, tmp_path / "in", tmp_path / "key.json")
    key = json.loads((tmp_path / "key.json").read_text())["cases"]
    return load(tmp_path / "in"), key, tmp_path


@pytest.fixture
def store(tmp_path):
    return Store(f"sqlite:///{tmp_path}/app.sqlite")


def call(*names):
    return Reply(tool_calls=[{"id": f"c-{n}", "name": n, "args": {}} for n in names], tokens_in=100, tokens_out=10, seconds=0.01)


def finding(cause, ids, admitted_by="supplier"):
    return say(mistake_admitted_by=admitted_by, reason="r", cause=cause, evidence_ids=ids)


def legal(passage="Rule 36(4)", query="input tax credit supplier details furnished FORM GSTR-1"):
    """The two model replies of the law step: a search, then a pick."""
    return [Reply(tool_calls=[{"id": "c-law", "name": "search_law", "args": {"query": query}}], tokens_in=100, tokens_out=10, seconds=0.01),
            say(why="It states the rule.", passage=passage)]  # fmt: skip


def say(**value):
    return Reply(text=json.dumps(value), tokens_in=100, tokens_out=10, seconds=0.01)


class Scripted:
    """Stands in for the model: plays back replies, or calls a function to choose one."""

    def __init__(self, replies):
        self.replies, self.seen = replies, []

    def chat(self, messages, tools=None, schema=None, max_tokens=0):
        self.seen.append(messages)
        r = self.replies(messages, tools, schema) if callable(self.replies) else self.replies.pop(0)
        if isinstance(r, Exception):
            raise r
        return r


def oracle(ds):
    """A predictable stand-in that investigates properly: reads three sources, then answers with the rules' answer."""
    from itc.matcher import reconcile

    cases = {ds.index[c.subject_id].id: c for c in reconcile(ds).cases}

    def reply(messages, tools, schema):
        if schema and "brief" in schema["properties"]:
            return say(brief="Check the filing record first.")
        if schema and "passage" in schema["properties"]:
            return say(why="w", passage=schema["properties"]["passage"]["enum"][0])
        if tools and tools[0]["function"]["name"] == "search_law":
            return legal()[0]
        if schema:  # the investigator's answer
            row_id = json.loads(messages[1]["content"].split("The row: ")[1].split("\n")[0])["id"]
            c = cases[row_id]
            if any("Rejected:" in str(m.get("content")) for m in messages):
                return finding("INSUFFICIENT_EVIDENCE", [])
            return finding(str(c.rule_cause), c.rule_evidence, "our_team" if c.rule_cause == "BOOKS_ENTRY_ERROR" else "supplier")
        if tools is None:
            return Reply(text="Dear supplier, no invoice number here.", tokens_in=50, tokens_out=20)
        done = [t["function"]["name"] for m in messages for t in m.get("tool_calls", [])]
        todo = [n for n in ("get_filing_status", "search_gstr2b", "read_notes", "search_books", "get_ims_actions") if n not in done]
        if len(todo) > 2:
            return call(todo[0], *todo[1:3])
        return call(*todo) if todo else Reply(text="ready", tokens_in=100, tokens_out=1)

    return reply
