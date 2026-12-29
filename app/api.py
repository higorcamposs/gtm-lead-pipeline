from contextlib import asynccontextmanager
from datetime import UTC, datetime
from typing import Literal
from uuid import uuid4

from fastapi import FastAPI, HTTPException
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .core import DATA, MODE, Collision, Event, db, ingest, init, log, seed

SQL = (DATA / "reconcile.sql").read_text()


@asynccontextmanager
async def lifespan(app):
    init()
    yield


app = FastAPI(title="Fluxo GTM", lifespan=lifespan)


@app.get("/health")
def health():
    with db() as c:
        c.execute("SELECT 1")
    return {"database": "ok", "mode": MODE}


@app.post("/webhook")
def webhook(event: Event):
    received = datetime.now(UTC)
    try:
        with db() as c:
            result = ingest(c, "webhook", event, received=received)
    except Collision:
        raise HTTPException(409, "Este ID já existe com outro conteúdo.")
    return {"event": event.id_evento, "result": result, "run": "webhook"}


@app.post("/api/demo/{scenario}")
def demo(scenario: Literal["normal", "duplicate", "429", "down", "invalid", "sla"]):
    run = uuid4().hex[:12]
    with db() as c:
        seed(c, run, scenario)
    return {"run": run}


class Resolution(BaseModel):
    contact: str = Field(min_length=1, max_length=260)
    note: str = Field(min_length=3, max_length=300)


@app.post("/api/{run}/resolve")
def resolve(run: str, resolution: Resolution):
    with db() as c:
        key = (run, resolution.contact)
        if len(resolution.note.strip()) < 3:
            raise HTTPException(422, "Adicione uma justificativa.")
        result = c.execute(
            """UPDATE reviews AS r SET resolved_at=now(),note=%s
                     FROM leads AS l WHERE l.run_id=r.run_id AND l.contact=r.contact
                     AND r.run_id=%s AND r.contact=%s AND r.resolved_at IS NULL
                     AND l.state NOT IN ('pending','working','retry')""",
            (resolution.note, *key),
        )
        if not result.rowcount:
            raise HTTPException(409, "Revisão indisponível ou triagem pendente.")
        log(c, key, "Revisão concluída", resolution.note)
    return {"ok": True}


@app.get("/api/runs/{run}")
def snapshot(run: str):
    with db() as c:
        c.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
        batch = c.execute("SELECT * FROM runs WHERE id=%s", (run,)).fetchone()
        if not batch:
            raise HTTPException(404, "Lote não encontrado")
        c.execute("SELECT set_config('gtm.run',%s,true)", (run,))
        return {
            "batch": batch,
            "mode": MODE,
            "batches": c.execute("""SELECT * FROM runs WHERE id NOT IN ('demo','webhook')
                                 ORDER BY created_at DESC LIMIT 12""").fetchall(),
            "leads": c.execute(
                """SELECT l.*,r.body,r.sent_at,r.sent_at<=l.due_at AS on_time,
                extract(epoch FROM (r.sent_at-l.received_at)) AS delay,
                v.reason AS review,v.resolved_at,v.note
                FROM leads l LEFT JOIN receipts r USING(run_id,contact)
                LEFT JOIN reviews v USING(run_id,contact)
                WHERE l.run_id=%s ORDER BY l.first_event""",
                (run,),
            ).fetchall(),
            "events": c.execute(
                "SELECT * FROM events WHERE run_id=%s ORDER BY horario,id_evento", (run,)
            ).fetchall(),
            "trace": c.execute(
                "SELECT * FROM trace WHERE run_id=%s ORDER BY id DESC", (run,)
            ).fetchall(),
            "accounts": c.execute(SQL).fetchall(),
        }


app.mount("/", StaticFiles(directory="static", html=True), name="dashboard")
