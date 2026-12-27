"""Everything the app remembers: runs, cases, each step taken, and every human decision.

SQLite on a laptop, Postgres in Docker. Same code for both.
"""

from __future__ import annotations

import os
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import (
    JSON,
    Column,
    Float,
    Integer,
    MetaData,
    String,
    Table,
    Text,
    create_engine,
    delete,
    event,
    func,
    insert,
    select,
    update,
)  # fmt: skip

meta = MetaData()
runs = Table(
    "runs", meta, Column("id", String, primary_key=True), Column("created", String), Column("mode", String),
    Column("model", String), Column("folder", String), Column("status", String), Column("stats", JSON),
)  # fmt: skip
cases = Table(
    "cases", meta, Column("run_id", String, primary_key=True), Column("id", String, primary_key=True),
    Column("data", JSON), Column("status", String), Column("answered_by", String), Column("cause", String),
    Column("owner", String), Column("rupees", Float), Column("finding", JSON), Column("calls", Integer),
    Column("tokens", Integer), Column("seconds", Float), Column("draft", Text), Column("draft_status", String),
    Column("position", Integer),
)  # fmt: skip
steps = Table(
    "steps", meta, Column("run_id", String, primary_key=True), Column("case_id", String, primary_key=True),
    Column("seq", Integer, primary_key=True), Column("actor", String), Column("kind", String),
    Column("payload", JSON), Column("tokens", Integer), Column("seconds", Float), Column("at", String),
)  # fmt: skip
decisions = Table(  # append-only
    "decisions", meta, Column("id", Integer, primary_key=True, autoincrement=True), Column("run_id", String),
    Column("case_id", String), Column("decision", String), Column("text", Text), Column("by", String), Column("at", String),
)  # fmt: skip

replies = Table(  # answers typed in by the user, so a case can be looked at again
    "replies", meta, Column("id", Integer, primary_key=True, autoincrement=True), Column("run_id", String),
    Column("case_id", String), Column("gstin", String), Column("author", String), Column("text", Text), Column("at", String),
)  # fmt: skip


def now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def database_url() -> str:
    return os.getenv("DATABASE_URL", "sqlite:///var/itc.sqlite")


class Store:
    def __init__(self, url: str | None = None):
        self.url = url or database_url()
        if self.url.startswith("sqlite:///"):
            Path(self.url[10:]).parent.mkdir(parents=True, exist_ok=True)
        sa_url = self.url.replace("postgresql://", "postgresql+psycopg://", 1)
        self.engine = create_engine(sa_url)
        if self.url.startswith("sqlite"):

            @event.listens_for(self.engine, "connect")
            def _pragmas(conn, _):
                conn.execute("PRAGMA journal_mode=WAL")
                conn.execute("PRAGMA busy_timeout=10000")

        meta.create_all(self.engine)

    def _rows(self, q) -> list[dict]:
        with self.engine.connect() as c:
            return [dict(r._mapping) for r in c.execute(q)]

    def _do(self, *qs) -> None:
        with self.engine.begin() as c:
            for q in qs:
                c.execute(q)

    def add_run(self, run_id: str, mode: str, model: str, folder: str, stats: dict, case_rows: list[dict]) -> None:
        with self.engine.begin() as c:
            c.execute(insert(runs).values(id=run_id, created=now(), mode=mode, model=model, folder=folder,
                                          status="running", stats=stats))  # fmt: skip
            if case_rows:
                c.execute(insert(cases), [{"run_id": run_id, "status": "waiting", "calls": 0, "tokens": 0,
                                           "seconds": 0.0, "position": i, **r} for i, r in enumerate(case_rows)])  # fmt: skip

    def run(self, run_id: str) -> dict | None:
        return next(iter(self._rows(select(runs).where(runs.c.id == run_id))), None)

    def runs(self) -> list[dict]:
        return self._rows(select(runs).order_by(runs.c.created.desc(), runs.c.mode))

    def set_run(self, run_id: str, **v) -> None:
        self._do(update(runs).where(runs.c.id == run_id).values(**v))

    def cases(self, run_id: str, status: str | None = None) -> list[dict]:
        q = select(cases).where(cases.c.run_id == run_id).order_by(cases.c.position)
        return self._rows(q.where(cases.c.status == status) if status else q)

    def case(self, run_id: str, case_id: str) -> dict | None:
        return next(iter(self._rows(select(cases).where(cases.c.run_id == run_id, cases.c.id == case_id))), None)

    def set_case(self, run_id: str, case_id: str, **v) -> None:
        self._do(update(cases).where(cases.c.run_id == run_id, cases.c.id == case_id).values(**v))

    def add_step(self, run_id: str, case_id: str, seq: int, actor: str, kind: str, payload: dict,
                 tokens: int = 0, seconds: float = 0.0) -> None:  # fmt: skip
        """Replaces the step if it already exists, so replaying after a crash leaves no duplicates."""
        key = (steps.c.run_id == run_id) & (steps.c.case_id == case_id) & (steps.c.seq == seq)
        self._do(delete(steps).where(key), insert(steps).values(
            run_id=run_id, case_id=case_id, seq=seq, actor=actor, kind=kind, payload=payload, tokens=tokens,
            seconds=seconds, at=now()))  # fmt: skip

    def steps(self, run_id: str, case_id: str) -> list[dict]:
        return self._rows(select(steps).where(steps.c.run_id == run_id, steps.c.case_id == case_id).order_by(steps.c.seq))

    def count_steps(self, run_id: str) -> int:
        return self._rows(select(func.count().label("n")).select_from(steps).where(steps.c.run_id == run_id))[0]["n"]

    def reply(self, run_id: str, case_id: str, gstin: str, author: str, text: str) -> None:
        """Files the answer and puts the case back in the queue, in one transaction."""
        seq = max((s["seq"] for s in self.steps(run_id, case_id)), default=0) + 1
        self._do(
            insert(replies).values(run_id=run_id, case_id=case_id, gstin=gstin, author=author, text=text, at=now()),
            insert(steps).values(run_id=run_id, case_id=case_id, seq=seq, actor=author, kind="reply", payload={"text": text},
                                 tokens=0, seconds=0.0, at=now()),
            update(cases).where(cases.c.run_id == run_id, cases.c.id == case_id).values(status="waiting", draft="", draft_status=None),
            update(runs).where(runs.c.id == run_id).values(status="running"),
        )  # fmt: skip

    def replies(self, run_id: str) -> list[dict]:
        return self._rows(select(replies).where(replies.c.run_id == run_id).order_by(replies.c.id))

    def decide(self, run_id: str, case_id: str, decision: str, text: str, by: str) -> None:
        self._do(
            insert(decisions).values(run_id=run_id, case_id=case_id, decision=decision, text=text, by=by, at=now()),
            update(cases).where(cases.c.run_id == run_id, cases.c.id == case_id).values(draft_status=decision, draft=text),
        )

    def decisions(self, run_id: str) -> list[dict]:
        return self._rows(select(decisions).where(decisions.c.run_id == run_id).order_by(decisions.c.id))
