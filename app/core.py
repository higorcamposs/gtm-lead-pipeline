"""Registro transacional, identidade global e política de contato."""

import csv
import hashlib
import json
import os
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Literal

import psycopg
from psycopg.rows import dict_row
from pydantic import BaseModel, ConfigDict, Field, field_validator

DATA = Path(__file__).resolve().parents[1] / "data"
MODE = os.getenv("AGENT_MODE", "mock")
if MODE not in ("mock", "glm"):
    raise ValueError("AGENT_MODE deve ser mock ou glm")
SLA = timedelta(minutes=15)
RISK = timedelta(minutes=3)
PAYLOAD_LIMIT = 8_000
QUEUED = ["pending", "working", "retry"]


class Event(BaseModel):
    # Provedores acrescentam campos sem aviso. Um campo a mais não pode custar um lead.
    model_config = ConfigDict(extra="ignore", str_strip_whitespace=True, str_max_length=256)
    id_evento: str = Field(pattern=r"^[A-Za-z0-9_-]{1,64}$")
    canal: Literal["LP", "Meta", "WhatsApp", "App"]
    email: str = Field(default="", pattern=r"^$|^[^\s@]+@[^\s@]+\.[^\s@]+$")
    empresa_dominio: str = Field(pattern=r"^[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)+$")
    utm_source: str = ""
    utm_campaign: str = ""
    horario: str = Field(pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    observacao: str = ""

    @field_validator("empresa_dominio")
    @classmethod
    def canonical(cls, v):
        return v.lower()


def db():
    return psycopg.connect(os.environ["DATABASE_URL"], row_factory=dict_row)


def rows(name):
    with (DATA / (name + ".csv")).open(encoding="utf8") as f:
        return list(csv.DictReader(f, delimiter=";"))


def log(c, key, kind, detail, alert=False):
    c.execute(
        "INSERT INTO trace(run_id,contact,kind,detail,alert) VALUES (%s,%s,%s,%s,%s)",
        (*key, kind, detail, alert),
    )


def review(c, key, reason, *, new_touch=False):
    # A mesma tarefa reúne os motivos distintos na ordem em que surgiram.
    saved = c.execute(
        """INSERT INTO reviews(run_id,contact,reason,reasons) VALUES (%s,%s,%s,ARRAY[%s]::text[])
           ON CONFLICT (run_id,contact) DO UPDATE
           SET resolved_at=NULL, note=NULL,
               reasons=CASE WHEN EXCLUDED.reason=ANY(reviews.reasons) THEN reviews.reasons
                            ELSE array_append(reviews.reasons, EXCLUDED.reason) END
           WHERE NOT (EXCLUDED.reason=ANY(reviews.reasons))
              OR (%s AND reviews.resolved_at IS NOT NULL)""",
        (*key, reason, reason, new_touch),
    )
    # O histórico mantém a conclusão anterior. Uma varredura repetida não a reabre.
    if saved.rowcount:
        log(c, key, "Revisão", reason, True)
    return bool(saved.rowcount)


def policy(c, event):
    if not event.email:
        return "Sem vínculo", "Identificação", "review", "Domínio não identifica uma pessoa."
    crm = c.execute(
        "SELECT * FROM crm WHERE lower(trim(email))=%s ORDER BY lead_id", (event.email.lower(),)
    ).fetchall()
    sheet = c.execute(
        "SELECT * FROM sheet WHERE lower(email_ou_dominio) IN (%s,%s)",
        (event.empresa_dominio, event.email.lower()),
    ).fetchall()
    funnel = crm[0]["funil"] if crm else "A definir"
    stage = crm[0]["estagio"] if crm else "Sem CRM"
    if any(r["estagio"] == "Descartado" for r in crm):
        return (
            funnel,
            "Descartado",
            "blocked",
            "CRM descartado. Exige requalificação antes de reabrir.",
        )
    if len({r["funil"] for r in crm}) > 1:
        return (
            "A revisar",
            "Conflito",
            "review",
            "Mesma pessoa nos dois funis. Confirmar proprietário, intenção e negócio ativo.",
        )
    if len(crm) > 1 or len(sheet) > 1:
        return (
            "A revisar",
            "Conflito",
            "review",
            "Há múltiplos negócios ou situações. Validar com o responsável.",
        )
    if stage == "Reunião agendada":
        return funnel, stage, "blocked", "Já existe reunião agendada. Evitar nova cadência."
    if event.email.lower().split("@")[1] != event.empresa_dominio:
        return funnel, stage, "review", "Domínio do e-mail difere da conta declarada."
    if sheet and (
        sheet[0]["situacao"] in ("Reunião", "Descartado") or (crm and sheet[0]["funil"] != funnel)
    ):
        return funnel, stage, "review", "Conferir situação ou funil com a operação."
    return funnel, stage, "pending", "Recebimento confirmado. Triagem pendente."


def stalled(c):
    """Filas vencidas há mais de um minuto sem nenhuma reserva ativa."""
    return c.execute(
        """SELECT l.run_id, count(*) AS total FROM leads l
           WHERE l.state=ANY(%s) AND l.next_try<now()-interval '1 minute'
           AND NOT EXISTS (
               SELECT 1 FROM leads active WHERE active.run_id=l.run_id
               AND active.state='working' AND active.next_try>now()
           )
           GROUP BY l.run_id""",
        (QUEUED,),
    ).fetchall()


def quarantine(c, body, errors, received=None):
    """Guarda a entrada recusada pelo contrato. Repetições somam entregas, sem novo alerta."""
    received = received or datetime.now(UTC)
    if isinstance(body, bytes):
        body = body.decode("utf-8", "replace")
    text = json.dumps(body, ensure_ascii=False, sort_keys=True, default=str)
    raw = text.encode("utf-8", "replace")
    text = raw.decode()
    fields = {
        ".".join(x for x in e["loc"] if isinstance(x, str) and x != "body") or "corpo": "ausente"
        if e["type"] == "missing"
        else "inválido"
        for e in errors
    }
    reason = "Entrada fora do contrato. " + ", ".join(f"{k}: {v}" for k, v in fields.items())
    if len(text) > PAYLOAD_LIMIT:
        reason = "Conteúdo truncado em 8.000 caracteres. " + reason
    item = c.execute(
        """INSERT INTO quarantine(digest,payload,reason,received_at,due_at)
           VALUES (%s,%s,%s,%s,%s)
           ON CONFLICT(digest) DO UPDATE SET deliveries=quarantine.deliveries+1
           RETURNING id,deliveries,reason""",
        (
            hashlib.sha256(raw).hexdigest(),
            text[:PAYLOAD_LIMIT],
            reason[:500],
            received,
            received + SLA,
        ),
    ).fetchone()
    contact = f"#{item['id']}"
    if item["deliveries"] == 1:
        log(c, ("webhook", contact), "Quarentena", item["reason"], True)
    return contact, item["reason"]


class Collision(Exception):
    pass


def ingest(c, run, e, scenario="normal", received=None):
    received = received or datetime.now(UTC)
    contact = e.email.lower() or "?" + e.id_evento
    key = (run, contact)
    new = c.execute(
        """INSERT INTO events (run_id,id_evento,canal,email,empresa_dominio,utm_source,utm_campaign,horario,observacao,contact,received_at) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                       ON CONFLICT DO NOTHING RETURNING id_evento""",
        (
            run,
            e.id_evento,
            e.canal,
            e.email,
            e.empresa_dominio,
            e.utm_source,
            e.utm_campaign,
            e.horario,
            e.observacao,
            contact,
            received,
        ),
    ).fetchone()
    if not new:
        old = c.execute(
            "SELECT * FROM events WHERE run_id=%s AND id_evento=%s", (run, e.id_evento)
        ).fetchone()
        old["horario"] = old["horario"].strftime("%H:%M")
        # A identidade ignora caixa no e-mail. A comparação do replay segue a mesma regra.
        old["email"] = old["email"].lower()
        sent_again = e.model_dump() | {"email": e.email.lower()}
        if any(old[k] != v for k, v in sent_again.items()):
            raise Collision(e.id_evento)
        return "replay"
    funnel, stage, state, why = policy(c, e)
    eligible = state == "pending"
    due = received + SLA
    lead = c.execute(
        """INSERT INTO leads
        (run_id,contact,first_event,funil,stage,state,reason,eligible,received_at,due_at)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING RETURNING contact""",
        (*key, e.id_evento, funnel, stage, state, why, eligible, received, due),
    ).fetchone()
    if not lead:
        # O novo toque fica em events. A triagem permanece ligada ao first_event.
        log(
            c,
            key,
            "Novo toque",
            f"{e.id_evento} · {e.canal}. Identidade já conhecida, sem novo envio.",
        )
        if state == "pending":
            return "touch"
        # Só restringir. Um bloqueio prevalece e a elegibilidade original mede o SLA.
        # O UPDATE serializa com o worker e invalida qualquer reserva já em andamento.
        changed = c.execute(
            """UPDATE leads SET state=%s, reason=%s, funil=%s, stage=%s,
                      lease=lease+1, verdict=NULL
               WHERE run_id=%s AND contact=%s AND state<>'blocked'""",
            (state, why, funnel, stage, *key),
        )
        if not changed.rowcount:
            return "blocked"
        if state == "review":
            review(c, key, why, new_touch=True)
        else:
            log(c, key, "Bloqueio", why)
        return state
    log(c, key, "Entrada", f"{e.id_evento} · {e.canal} · {stage}")
    if state == "review":
        review(c, key, why)
    elif state == "blocked":
        log(c, key, "Bloqueio", why)
    else:
        # O canal é simulado: gravar o recibo é o próprio envio. O relógio da
        # amostra é virtual, o de webhooks começa no servidor, antes de abrir a conexão.
        if run == "webhook":
            sent = c.execute("SELECT clock_timestamp() AS ts").fetchone()["ts"]
        else:
            sent = received + timedelta(seconds=720 if scenario == "sla" else 2)
        if sent >= due - RISK:
            log(
                c,
                key,
                "SLA vencido" if sent > due else "Alerta SLA",
                "Confirmação registrada após 15 minutos."
                if sent > due
                else "Confirmação de contingência registrada dentro do prazo.",
                True,
            )
            review(c, key, "Conferir atendimento em risco de atraso.")
        c.execute(
            "INSERT INTO receipts VALUES (%s,%s,%s,%s)",
            (
                *key,
                sent,
                "Recebemos sua solicitação. Nossa equipe vai verificar os próximos passos.",
            ),
        )
        log(c, key, "Resposta", "Confirmação simulada registrada antes da triagem.")
    return state


def seed(c, run, scenario):
    c.execute("INSERT INTO runs(id,scenario) VALUES (%s,%s)", (run, scenario))
    sample = [Event(**r) for r in rows("events")]
    for event in sample:
        when = datetime.strptime("2000-01-01 " + event.horario, "%Y-%m-%d %H:%M").replace(
            tzinfo=UTC
        )
        ingest(c, run, event, scenario, when)
    if scenario == "duplicate":
        for event in sample:
            if ingest(c, run, event, scenario) != "replay":
                raise RuntimeError("Replay gerou efeito inesperado.")
        log(
            c, (run, None), "Replay", "20 entregas repetidas ignoradas. Nenhuma resposta adicional."
        )


def init():
    with db() as c:
        c.execute("SELECT pg_advisory_xact_lock(1841)")
        c.execute((DATA / "schema.sql").read_text())
        for table in ["crm", "sheet"]:
            for row in rows(table):
                placeholders = ",".join(["%s"] * len(row))
                c.execute(
                    f"INSERT INTO {table} VALUES ({placeholders}) ON CONFLICT DO NOTHING",
                    tuple(row.values()),
                )
        c.execute(
            "INSERT INTO runs(id,scenario) VALUES ('webhook','webhook') ON CONFLICT DO NOTHING"
        )
        if not c.execute("SELECT 1 FROM runs WHERE id='demo'").fetchone():
            seed(c, "demo", "normal")
