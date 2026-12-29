"""Trabalhador com reserva temporária. Nenhuma transação fica aberta durante a IA."""

import json
import logging
import os
import random
import time
import traceback
import urllib.request
from pathlib import Path
from typing import Literal
from urllib.error import HTTPError

from psycopg.types.json import Jsonb
from pydantic import BaseModel, ConfigDict, Field

from .core import MODE, db, log, review, rows

logger = logging.getLogger(__name__)

MODEL = "zai-org/GLM-5.3-Flash"
URL = "https://inference.hetzner.com/v1/chat/completions"
PRIMARY, SECONDARY = "Cadastro A", "Cadastro B"
FIELDS = ("porte", "segmento")
PROFILES = {(r["fonte"], r["dominio"]): r for r in rows("enriquecimento")}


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
            reason=f"Porte {signals['porte'].lower()}, {signals['segmento'].lower()}. "
            "Confirmar necessidade com o SDR.",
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
                            "e reason em português com 5 a 260 caracteres. Sem cadastro, porte ou segmento, revisar. "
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
    """Fonte primária sintética. Retry-After em segundos."""
    if job["scenario"] == "429" or (job["first_event"] in ("E06", "E11") and job["attempts"] == 1):
        return 429, 2, {}
    found = PROFILES.get((PRIMARY, job["empresa_dominio"]))
    return (200, 0, found) if found else (404, 0, {})


def process(job):
    attempt = job["attempts"]
    # Reservas esgotadas não voltam à etapa que pode estar derrubando o worker.
    status, wait, info = enrich(job) if attempt <= 3 else (None, 0, {})
    entries = []
    provider, agent, latency, decision, tokens = None, None, None, None, None
    profile, missing = {}, []
    delay = 0
    if attempt > 3:
        state, why = "review", "Reservas esgotadas. Verificar a execução interrompida."
    elif status == 429 and attempt < 3:
        delay = max(wait, 2 ** (attempt - 1)) + random.uniform(0, 0.45)
        state, why = "retry", f"HTTP 429 · tentativa {attempt} · nova tentativa em {delay:.1f}s"
        entries.append(("Retry", why, True))
    else:
        profile = {f: info[f] for f in FIELDS if info.get(f)}
        used = [PRIMARY] if profile else []
        detail = f"{PRIMARY} · HTTP {status} · tentativa {attempt}"
        entries.append(("Enriquecimento", detail, status == 429))
        if len(profile) < len(FIELDS):
            # A segunda fonte só completa o que falta, sem sobrescrever a primeira.
            backup = PROFILES.get((SECONDARY, job["empresa_dominio"]), {})
            found = {f: backup[f] for f in FIELDS if f not in profile and backup.get(f)}
            profile |= found
            used += [SECONDARY] if found else []
            entries.append(("Cascata", f"{SECONDARY} · {', '.join(found) or 'sem dados'}", False))
        provider = " + ".join(used) or "Nenhuma fonte"
        missing = [f for f in FIELDS if f not in profile]
    if missing:
        # Sem perfil não há o que qualificar. O agente nem é chamado.
        gap = "sem " + " e ".join(missing) + " nas fontes consultadas"
        start = "Sem cadastro no CRM e " + gap if job["stage"] == "Sem CRM" else gap.capitalize()
        state, why = "review", start + ". Validar o perfil antes de qualificar."
    elif provider:
        info = {
            "cadastro": job["stage"],
            "funil": job["funil"],
            **profile,
            "canal": job["canal"],
            "utm_completa": bool(job["utm_source"] and job["utm_campaign"]),
        }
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
                     verdict=%s,tokens=%s,porte=%s,segmento=%s,next_try=now()+%s*interval '1 second'
                     WHERE run_id=%s AND contact=%s AND lease=%s AND state='working'""",
            (
                state,
                why,
                provider,
                agent,
                latency,
                Jsonb(decision),
                tokens,
                profile.get("porte"),
                profile.get("segmento"),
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


def fail(job, err):
    """Erro inesperado: traceback no log, local no painel e revisão após três tentativas."""
    logger.exception(
        "Falha no lote %s, evento %s, tentativa %s",
        job["run_id"],
        job["first_event"],
        job["attempts"],
    )
    frames = traceback.extract_tb(err.__traceback__)
    own = [f for f in frames if Path(f.filename).parent == Path(__file__).parent]
    frame = (own or frames)[-1]
    where = f"{type(err).__name__} em {Path(frame.filename).name}:{frame.lineno} ({frame.name})"
    last = job["attempts"] >= 3
    why = "Erro no processamento. Verificar manualmente." if last else "Erro. Nova tentativa."
    key = (job["run_id"], job["contact"])
    with db() as c:
        saved = c.execute(
            """UPDATE leads SET state=%s,reason=%s,next_try=now()+%s*interval '1 second'
               WHERE run_id=%s AND contact=%s AND lease=%s AND state='working'""",
            ("review" if last else "retry", why, 2 ** job["attempts"], *key, job["lease"]),
        )
        if not saved.rowcount:
            return
        log(c, key, "Falha no worker", f"{where} · tentativa {job['attempts']}", True)
        if last:
            review(c, key, why)


def step(run=None):
    job = claim(run)
    if not job:
        return False
    try:
        process(job)
    except Exception as err:  # noqa: BLE001 - um contato com erro não pode parar a fila.
        fail(job, err)
    return True


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    while True:
        try:
            if not step():
                time.sleep(0.65)
        except Exception:
            logger.exception("Worker sem acesso à fila. Nova tentativa em 2s.")
            time.sleep(2)
