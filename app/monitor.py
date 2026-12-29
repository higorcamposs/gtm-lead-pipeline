"""Vigia de prazos e envio de alertas. Continua ativo com o worker parado."""

import json
import logging
import os
import time
import urllib.request

from .core import QUEUED, RISK, db, log, review, stalled

logger = logging.getLogger(__name__)

# Retry e revisão ficam só no painel: avisar sobre tudo ensina a ignorar o canal.
URGENT = [
    "Alerta SLA",
    "SLA em risco",
    "SLA vencido",
    "Revisão em risco",
    "Revisão vencida",
    "Fila parada",
    "Quarentena",
    "Falha no agente",
    "Falha no worker",
]


def once(c, key, kind, detail):
    """Um alerta por contato e tipo, mesmo com varreduras repetidas."""
    seen = c.execute(
        "SELECT 1 FROM trace WHERE run_id=%s AND contact=%s AND kind=%s", (*key, kind)
    ).fetchone()
    if not seen:
        log(c, key, kind, detail, True)


def review_alert(c, key, late):
    # O prazo interno começa na entrada, inclusive para casos sem contato elegível.
    if late:
        once(c, key, "Revisão vencida", "Caso aberto há 15 minutos. Priorizar a análise humana.")
    else:
        once(c, key, "Revisão em risco", "Caso aberto há 12 minutos. Verificar a pendência.")


def sweep():
    with db() as c:
        # Serializa varreduras concorrentes para não duplicar alertas.
        c.execute("SELECT pg_advisory_xact_lock(1842)")
        for queue in stalled(c):
            recent = c.execute(
                """SELECT 1 FROM trace WHERE run_id=%s AND kind='Fila parada'
                   AND created_at > now()-interval '10 minutes'""",
                (queue["run_id"],),
            ).fetchone()
            if not recent:
                detail = f"{queue['total']} contato(s) sem processamento. Verificar o worker."
                log(c, (queue["run_id"], None), "Fila parada", detail, True)

        # Só webhooks têm prazo real. Os lotes do laboratório usam relógio virtual.
        for lead in c.execute(
            """SELECT l.run_id, l.contact, l.state, l.due_at<=now() AS late,
                      l.eligible AND r.sent_at IS NULL AS missing_receipt,
                      v.contact IS NOT NULL AND v.resolved_at IS NULL AS open_review
               FROM leads l LEFT JOIN receipts r USING(run_id,contact)
               LEFT JOIN reviews v USING(run_id,contact)
               WHERE l.run_id='webhook' AND l.due_at-%s<=now()
               AND (l.state=ANY(%s) OR (v.contact IS NOT NULL AND v.resolved_at IS NULL)
                    OR (l.eligible AND r.sent_at IS NULL))
               FOR UPDATE OF l""",
            (RISK, QUEUED),
        ).fetchall():
            key = (lead["run_id"], lead["contact"])
            open_review = lead["open_review"]
            stuck = lead["state"] in QUEUED
            missing = lead["missing_receipt"]
            receipt_reason = "Sem recibo de primeira resposta. Conferir o canal de entrega."
            timeout_reason = "Triagem não concluída a tempo. Assumir o atendimento."
            if missing:
                # A entrega pode ter ocorrido. Conferir com o provedor antes de reenviar.
                kind = "SLA vencido" if lead["late"] else "SLA em risco"
                once(c, key, kind, receipt_reason)
                if review(c, key, receipt_reason):
                    open_review = True
            if stuck or (missing and lead["state"] == "ready"):
                # Nunca substituir um bloqueio comercial por uma revisão de entrega.
                c.execute(
                    """UPDATE leads SET state='review', reason=%s, lease=lease+1, verdict=NULL
                       WHERE run_id=%s AND contact=%s""",
                    (timeout_reason if stuck else receipt_reason, *key),
                )
            if stuck:
                review(c, key, timeout_reason)
                open_review = True
            if open_review:
                review_alert(c, key, lead["late"])

        for item in c.execute(
            """SELECT id, due_at<=now() AS late FROM quarantine
               WHERE resolved_at IS NULL AND due_at-%s<=now()""",
            (RISK,),
        ).fetchall():
            review_alert(c, ("webhook", f"#{item['id']}"), item["late"])


def dispatch(url):
    """Tenta entregar por até uma hora. O destino deve deduplicar pelo ID do alerta."""
    with db() as c:
        alerts = c.execute(
            """SELECT t.id, t.run_id AS lote, coalesce(l.first_event,t.contact) AS caso,
                      t.kind AS tipo, t.detail AS detalhe
               FROM trace t LEFT JOIN leads l USING(run_id,contact)
               WHERE t.alert AND t.delivered_at IS NULL AND t.kind=ANY(%s)
               AND t.created_at>now()-interval '1 hour' ORDER BY t.id LIMIT 50""",
            (URGENT,),
        ).fetchall()
    if not alerts:
        return 0
    # Nenhuma transação aberta durante o HTTP. Nenhum e-mail sai: o caso vai pelo ID do evento.
    request = urllib.request.Request(
        url,
        method="POST",
        headers={"Content-Type": "application/json"},
        data=json.dumps({"alertas": alerts}).encode(),
    )
    with urllib.request.urlopen(request, timeout=3):
        pass
    with db() as c:
        c.execute(
            "UPDATE trace SET delivered_at=now() WHERE id=ANY(%s)", ([a["id"] for a in alerts],)
        )
    return len(alerts)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    destination = os.getenv("ALERT_WEBHOOK_URL")
    while True:
        try:
            sweep()
        except Exception:
            logger.exception("Varredura de prazos falhou. Nova tentativa em 5s.")
        try:
            if destination:
                dispatch(destination)
        except Exception as err:  # noqa: BLE001 - o alerta segue pendente para a próxima volta.
            logger.warning(
                "Canal de alertas indisponível (%s). Nova tentativa em 5s.", type(err).__name__
            )
        time.sleep(5)
