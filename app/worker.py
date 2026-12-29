"""Trabalhador com reserva temporária. Nenhuma transação fica aberta durante a IA."""

import json
import os
import random
import time
import urllib.request
from typing import Literal
from urllib.error import HTTPError

from psycopg.types.json import Jsonb
from pydantic import BaseModel, ConfigDict, Field

from .core import MODE, db, log, review

MODEL = "zai-org/GLM-5.3-Flash"
URL = "https://inference.hetzner.com/v1/chat/completions"


class Decision(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    action: Literal["qualificar", "revisar"]
    reason: str = Field(min_length=5, max_length=260)


def triage(signals, scenario):
    if scenario == "down":
        raise TimeoutError("Simulação")
    if scenario == "invalid":
        return Decision.model_validate_json('{"action":"enviar"}'), None
    if MODE == "mock":
        if signals["cadastro"] == "Sem CRM":
            return Decision(
                action="revisar", reason="Validar cadastro e responsável antes de qualificar."
            ), None
        return Decision(
            action="qualificar",
            reason="Cadastro localizado. Confirmar necessidade e perfil com o SDR.",
        ), None
    if not os.getenv("HETZNER_INFERENCE_TOKEN"):
        raise ValueError("Credencial ausente")
    request = urllib.request.Request(
        URL,
        method="POST",
        headers={
            "Authorization": "Bearer " + os.environ["HETZNER_INFERENCE_TOKEN"],
            "Content-Type": "application/json",
        },
        data=json.dumps(
            {
                "model": MODEL,
                "temperature": 0,
                "reasoning_effort": "low",
                "max_tokens": 512,
                "messages": [
                    {
                        "role": "system",
                        "content": (
                            "Triagem B2B. Responda só JSON sem markdown, com action igual a qualificar ou revisar "
                            "e reason em português com 5 a 260 caracteres. Sem cadastro ou evidência, revisar. "
                            "Qualificar sugere análise por SDR. Nunca invente porte, intenção ou conversão."
                        ),
                    },
                    {"role": "user", "content": json.dumps(signals)},
                ],
            }
        ).encode(),
    )
    with urllib.request.urlopen(request, timeout=8) as response:
        data = json.load(response)
    raw = data["choices"][0]["message"]["content"]
    return Decision.model_validate_json(raw), data.get("usage", {}).get("total_tokens")


def claim(run=None):
    with db() as c:
        job = c.execute(
            """SELECT l.*, r.scenario, e.canal, e.utm_source, e.utm_campaign, e.empresa_dominio
          FROM leads l JOIN runs r ON r.id=l.run_id
          JOIN events e ON e.run_id=l.run_id AND e.id_evento=l.first_event
          WHERE state IN ('pending','retry','working') AND next_try<=now()
          AND (%s::text IS NULL OR l.run_id=%s)
          ORDER BY next_try,l.first_event LIMIT 1 FOR UPDATE OF l SKIP LOCKED""",
            (run, run),
        ).fetchone()
        if not job:
            return None
        key = (job["run_id"], job["contact"])
        if job["state"] == "working":
            log(c, key, "Reserva vencida", "Retomada após interrupção do worker.", True)
        job["lease"] += 1
        job["attempts"] += 1
        c.execute(
            """UPDATE leads SET attempts=attempts+1, lease=lease+1, state='working',
                  next_try=now()+interval '30 seconds' WHERE run_id=%s AND contact=%s""",
            key,
        )
        return job


def enrich(job):
    # Respostas HTTP sintéticas. Retry-After em segundos.
    if job["scenario"] == "429" or (job["first_event"] in ("E06", "E11") and job["attempts"] == 1):
        return 429, 2, None
    if job["stage"] == "Sem CRM":
        return 404, 0, None
    return 200, 0, {"cadastro": job["stage"], "funil": job["funil"]}


def process(job):
    status, wait, info = enrich(job)
    attempt = job["attempts"]
    entries = []
    provider, agent, latency, decision, tokens = None, None, None, None, None
    delay = 0
    if attempt > 3:
        state, why = "review", "Reservas esgotadas. Verificar a execução interrompida."
    elif status == 429 and attempt < 3:
        delay = max(wait, 2 ** (attempt - 1)) + random.uniform(0, 0.45)
        state, why = "retry", f"HTTP 429 · tentativa {attempt} · nova tentativa em {delay:.1f}s"
        entries.append(("Retry", why, True))
    else:
        provider = "Base CRM" if info else "Planilha da operação"
        entries.append(
            ("Enriquecimento", f"Fonte primária HTTP {status} · tentativa {attempt}", status == 429)
        )
        if not info:
            # A segunda consulta fornece sinal de cobertura, nunca identidade.
            with db() as c:
                record = c.execute(
                    "SELECT funil FROM sheet WHERE email_ou_dominio=%s ORDER BY linha LIMIT 1",
                    (job["empresa_dominio"],),
                ).fetchone()
            info = {
                "cadastro": job["stage"],
                "funil": job["funil"],
                "presente_na_planilha": bool(record),
            }
            label = (
                "Conta na planilha · " + record["funil"]
                if record
                else "Domínio ausente na planilha"
            )
            entries.append(("Cascata", label, False))
        info.update(
            canal=job["canal"], utm_completa=bool(job["utm_source"] and job["utm_campaign"])
        )
        agent = MODEL if MODE == "glm" else "Simulado"
        if job["scenario"] in ("down", "invalid"):
            agent = "Falha simulada"
        start = time.monotonic()
        try:
            verdict, tokens = triage(info, job["scenario"])
            decision = verdict.model_dump()
            state, why = ("review" if verdict.action == "revisar" else "ready"), verdict.reason
            entries.append(("Agente", verdict.action + " · " + why, False))
            if job["stage"] == "Sem CRM":
                state, why = "review", "Sem cadastro no CRM. Validar responsável e funil."
        except HTTPError as exc:
            state, why = "review", f"Agente retornou HTTP {exc.code}. Verificar manualmente."
            entries.append(("Falha no agente", why, True))
        except (OSError, ValueError, KeyError, IndexError, TypeError) as exc:
            state, why = (
                "review",
                f"Agente sem resposta válida ({type(exc).__name__}). Verificar manualmente.",
            )
            entries.append(("Falha no agente", why, True))
        latency = round((time.monotonic() - start) * 1000)
    key = (job["run_id"], job["contact"])
    with db() as c:
        saved = c.execute(
            """UPDATE leads SET state=%s,reason=%s,provider=%s,agent=%s,latency_ms=%s,
                     verdict=%s,tokens=%s,next_try=now()+%s*interval '1 second'
                     WHERE run_id=%s AND contact=%s AND lease=%s AND state='working'""",
            (
                state,
                why,
                provider,
                agent,
                latency,
                Jsonb(decision),
                tokens,
                delay,
                *key,
                job["lease"],
            ),
        )
        if not saved.rowcount:
            return
        for entry in entries:
            log(c, key, *entry)
        if state == "review":
            review(c, key, why)


if __name__ == "__main__":
    while True:
        try:
            task = claim()
            if task:
                process(task)
            else:
                time.sleep(0.65)
        except Exception as err:  # noqa: BLE001 - a reserva expira e o trabalho volta para a fila.
            print("Worker retomará em 2s:", type(err).__name__, flush=True)
            time.sleep(2)
