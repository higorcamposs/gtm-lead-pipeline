"""Testes no mesmo PostgreSQL, em schema efêmero separado das demonstrações."""

import json
import os
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, HTTPServer
from unittest.mock import patch
from urllib.error import HTTPError
from uuid import uuid4

from psycopg import sql
from pydantic import ValidationError

from app import worker
from app.api import SQL, Alerts, Resolution, health, resolve, snapshot, webhook
from app.core import Collision, Event, db, ingest, init, quarantine, review, rows, seed
from app.monitor import dispatch, sweep
from app.worker import claim, process, step


class Pipeline(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.schema = "test_" + uuid4().hex
        with db() as c:
            c.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(cls.schema)))
        cls.env = patch.dict(os.environ, PGOPTIONS="-c search_path=" + cls.schema)
        cls.env.start()
        cls.mode = patch.object(worker, "MODE", "mock")
        cls.mode.start()
        init()

    @classmethod
    def tearDownClass(cls):
        cls.env.stop()
        cls.mode.stop()
        with db() as c:
            c.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(cls.schema)))

    def batch(self, scenario):
        run = uuid4().hex
        with db() as c:
            seed(c, run, scenario)
        return run

    def finish(self, run):
        for _ in range(60):
            with db() as c:
                c.execute(
                    "UPDATE leads SET next_try=now() WHERE run_id=%s AND state='retry'", (run,)
                )
            job = claim(run)
            if not job:
                return snapshot(run)
            process(job)
        self.fail("Fila não esvaziou")

    def test_base(self):
        s = self.finish("demo")
        self.assertEqual([len(s[k]) for k in ("events", "leads", "accounts")], [20, 16, 14])
        self.assertEqual(sum(l["on_time"] is True for l in s["leads"]), 11)
        self.assertEqual(sum(l["review"] is not None for l in s["leads"]), 8)
        leads = {l["first_event"]: l for l in s["leads"]}
        self.assertEqual(
            {i for i, l in leads.items() if not l["eligible"]}, {"E01", "E03", "E07", "E15", "E17"}
        )
        self.assertEqual({i for i, l in leads.items() if l["attempts"] == 2}, {"E06", "E11"})
        self.assertEqual(leads["E17"]["state"], "blocked")
        self.assertEqual(sum(a["crm"] for a in s["accounts"]), 10)
        self.assertEqual(sum(a["sheet"] for a in s["accounts"]), 13)
        self.assertEqual(sum(a["partial_utm"] for a in s["accounts"]), 11)
        self.assertEqual(
            {a["domain"] for a in s["accounts"] if a["coverage"] == "Fora do CRM"},
            {x + "exemplo.com.br" for x in ("gama", "theta", "lambda")},
        )

    def test_duplicates_and_conflict(self):
        run = self.batch("duplicate")
        event = Event(**rows("events")[1])
        with db() as c:
            self.assertEqual(ingest(c, run, event), "replay")
            with self.assertRaises(Collision):
                ingest(c, run, event.model_copy(update={"canal": "App"}))
        self.assertEqual(len(snapshot(run)["events"]), 20)

    def test_concurrent_webhook(self):
        e = Event(**rows("events")[1])
        with ThreadPoolExecutor(4) as pool:
            results = list(pool.map(lambda _: webhook(e)["result"], range(6)))
        self.assertEqual(results.count("replay"), 5)
        self.assertEqual(results.count("pending"), 1)
        leads = [l for l in snapshot("webhook")["leads"] if l["contact"] == e.email]
        self.assertEqual(len(leads), 1)

    def test_fallbacks(self):
        for fault in ("down", "invalid", "429", "sla"):
            with self.subTest(fault=fault):
                s = self.finish(self.batch(fault))
                for l in s["leads"]:
                    if not l["eligible"]:
                        continue
                    self.assertTrue(l["on_time"])
                    if fault == "429":
                        self.assertEqual(l["attempts"], 3)
                        self.assertNotIn("Cadastro A", l["provider"])
                    else:
                        self.assertIsNotNone(l["review"])
                    if fault == "sla":
                        self.assertEqual(l["delay"], 720)

    def test_reclaim_after_crash(self):
        run = self.batch("normal")
        job = claim(run)
        with db() as c:
            c.execute(
                """UPDATE leads SET next_try=now()-interval '1 hour'
                      WHERE run_id=%s AND contact=%s""",
                (run, job["contact"]),
            )
        new = claim(run)
        self.assertEqual(new["lease"], job["lease"] + 1)
        process(job)
        process(new)
        result = next(l for l in snapshot(run)["leads"] if l["contact"] == job["contact"])
        self.assertEqual(result["attempts"], 2)
        self.assertEqual(result["state"], "ready")

    def test_same_domain_distinct_people(self):
        run = self.batch("normal")
        e = Event(**rows("events")[0]).model_copy(
            update={"id_evento": "X1", "email": "outra@alfaexemplo.com.br"}
        )
        with db() as c:
            self.assertEqual(ingest(c, run, e), "review")
        s = snapshot(run)
        self.assertEqual(len(s["leads"]), 17)
        alfa = next(a for a in s["accounts"] if a["domain"] == "alfaexemplo.com.br")
        self.assertEqual(alfa["people"], 2)
        self.assertEqual(alfa["crm"], 1)

    def test_model_has_no_authority(self):
        run = self.batch("normal")
        with patch.object(
            worker,
            "triage",
            return_value=(worker.Decision(action="qualificar", reason="Teste de controle"), 1),
        ):
            s = self.finish(run)
        for l in s["leads"]:
            if not l["eligible"]:
                self.assertIsNone(l["sent_at"])
                self.assertIsNone(l["verdict"])
            if l["stage"] == "Sem CRM":
                self.assertEqual(l["state"], "review")

    def test_auth_error_goes_to_review(self):
        run = self.batch("normal")
        job = claim(run)
        with patch.object(
            worker, "triage", side_effect=HTTPError("mock", 401, "Unauthorized", {}, None)
        ):
            process(job)
        s = snapshot(run)
        case = next(l for l in s["leads"] if l["contact"] == job["contact"])
        self.assertTrue(case["on_time"])
        self.assertIn("HTTP 401", case["review"])
        self.assertIsNone(case["verdict"])

    def receive(self, i, **changes):
        base = {"id_evento": i, "email": f"{i.lower()}@betaexemplo.com.br", "canal": "LP"}
        webhook(Event(**{**rows("events")[1], **base, **changes}))
        return changes.get("email", base["email"]) or "?" + i

    def age(self, contact, minutes):
        with db() as c:
            c.execute(
                """UPDATE leads SET due_at=now()+interval '15 minutes'-%s*interval '1 minute'
                   WHERE run_id='webhook' AND contact=%s""",
                (minutes, contact),
            )

    def alerts(self, contact):
        kinds = ("SLA em risco", "SLA vencido", "Revisão em risco", "Revisão vencida")
        trace = snapshot("webhook")["trace"]
        return [t["kind"] for t in trace if t["contact"] == contact and t["kind"] in kinds][::-1]

    def test_monitor_escalates_open_review_once(self):
        contact = self.receive("M1", email="")
        self.age(contact, 11)
        sweep()
        self.assertEqual(self.alerts(contact), [])
        self.age(contact, 12)
        sweep()
        sweep()
        self.assertEqual(self.alerts(contact), ["Revisão em risco"])
        self.age(contact, 16)
        sweep()
        sweep()
        self.assertEqual(self.alerts(contact), ["Revisão em risco", "Revisão vencida"])

    def test_monitor_ignores_resolved_review(self):
        contact = self.receive("M2", email="")
        resolve("webhook", Resolution(contact=contact, note="Atendido por telefone"))
        self.age(contact, 60)
        sweep()
        self.assertEqual(self.alerts(contact), [])

    def test_monitor_takes_stuck_triage_from_worker(self):
        contact = self.receive("M3")
        with db() as c:
            c.execute(
                """UPDATE leads SET next_try=now()-interval '1 day'
                   WHERE run_id='webhook' AND contact=%s""",
                (contact,),
            )
        job = claim("webhook")
        self.assertEqual(job["contact"], contact)
        self.age(contact, 13)
        sweep()
        process(job)
        lead = next(l for l in snapshot("webhook")["leads"] if l["contact"] == contact)
        self.assertEqual(lead["state"], "review")
        self.assertIn("Assumir o atendimento", lead["review"])
        self.assertIsNone(lead["verdict"])

        self.assertEqual(self.alerts(contact), ["Revisão em risco"])

    def test_receipt_on_time_with_overdue_review(self):
        contact = self.receive("R1")
        self.age(contact, 16)
        with db() as c:
            c.execute(
                """UPDATE receipts SET sent_at=now()-interval '16 minutes'
                         WHERE run_id='webhook' AND contact=%s""",
                (contact,),
            )
        sweep()
        sweep()
        self.assertEqual(self.alerts(contact), ["Revisão vencida"])
        lead = next(l for l in snapshot("webhook")["leads"] if l["contact"] == contact)
        self.assertTrue(lead["on_time"])

    def without_receipt(self, contact):
        with db() as c:
            c.execute("DELETE FROM receipts WHERE run_id='webhook' AND contact=%s", (contact,))

    def lead(self, contact, run="webhook"):
        return next(l for l in snapshot(run)["leads"] if l["contact"] == contact)

    def test_missing_receipt_is_monitored_after_triage(self):
        contact = self.receive(
            "R2", email="joao@kappaexemplo.com.br", empresa_dominio="kappaexemplo.com.br"
        )
        self.finish("webhook")
        self.assertEqual(self.lead(contact)["state"], "ready")
        self.without_receipt(contact)
        self.age(contact, 11)
        sweep()
        self.assertIsNone(self.lead(contact)["review"])
        self.age(contact, 12)
        sweep()
        sweep()
        lead = self.lead(contact)
        self.assertEqual(lead["state"], "review")
        self.assertIn("Sem recibo", lead["review"])
        self.assertIsNone(lead["verdict"])
        self.assertIsNone(lead["sent_at"])
        self.assertTrue(lead["eligible"])
        self.age(contact, 16)
        sweep()
        sweep()
        self.assertEqual(
            self.alerts(contact),
            ["SLA em risco", "Revisão em risco", "SLA vencido", "Revisão vencida"],
        )
        actions = [t["kind"] for t in snapshot("webhook")["trace"] if t["contact"] == contact]
        self.assertEqual(actions.count("Resposta"), 1)
        self.assertEqual(actions.count("Revisão"), 1)
        resolve("webhook", Resolution(contact=contact, note="Entrega verificada"))
        sweep()
        self.assertEqual(self.lead(contact)["note"], "Entrega verificada")

    def test_missing_receipt_and_stuck_triage_share_one_task(self):
        contact = self.receive("R3")
        self.without_receipt(contact)
        self.age(contact, 16)
        sweep()
        sweep()
        lead = self.lead(contact)
        self.assertEqual(lead["state"], "review")
        self.assertEqual(len(lead["review_reasons"]), 2)
        self.assertIn("Sem recibo", " ".join(lead["review_reasons"]))
        self.assertIn("Assumir o atendimento", " ".join(lead["review_reasons"]))
        self.assertEqual(self.alerts(contact), ["SLA vencido", "Revisão vencida"])

    def test_new_receipt_problem_reopens_closed_review(self):
        contact = self.receive("R4")
        self.receive("R4b", email=contact, empresa_dominio="outra.example")
        resolve("webhook", Resolution(contact=contact, note="Identidade conferida"))
        self.without_receipt(contact)
        self.age(contact, 12)
        sweep()
        sweep()
        lead = self.lead(contact)
        self.assertEqual(len(lead["review_reasons"]), 2)
        self.assertIsNone(lead["resolved_at"])
        self.assertIsNone(lead["note"])
        self.assertTrue(
            any(
                t["contact"] == contact and t["detail"] == "Identidade conferida"
                for t in snapshot("webhook")["trace"]
            )
        )

    def test_missing_receipt_cannot_release_block(self):
        contact = self.receive("R5")
        with db() as c:
            c.execute(
                "UPDATE leads SET state='blocked' WHERE run_id='webhook' AND contact=%s", (contact,)
            )
        self.without_receipt(contact)
        self.age(contact, 12)
        sweep()
        self.assertEqual(self.lead(contact)["state"], "blocked")
        self.assertIn("Sem recibo", self.lead(contact)["review"])

    def test_other_batch_cannot_mask_stalled_queue(self):
        slow, active = self.batch("normal"), self.batch("normal")
        with db() as c:
            c.execute(
                "UPDATE leads SET next_try=now()-interval '2 minutes' WHERE run_id=ANY(%s)",
                ([slow, active],),
            )
        job = claim(active)
        sweep()
        for run, expected in ((slow, 1), (active, 0)):
            self.assertEqual(
                sum(t["kind"] == "Fila parada" for t in snapshot(run)["trace"]), expected
            )
        process(job)
        self.finish(slow)
        self.finish(active)

    def test_stalled_queue_alerts_once(self):
        run = self.batch("normal")
        with db() as c:
            c.execute("UPDATE leads SET next_try=now() WHERE state='working'")
            c.execute(
                "UPDATE leads SET next_try=now()-interval '2 minutes' WHERE run_id=%s", (run,)
            )
        self.assertEqual(health()["queue"], "parada")
        sweep()
        sweep()
        self.assertEqual(sum(t["kind"] == "Fila parada" for t in snapshot(run)["trace"]), 1)
        self.finish(run)

    def test_invalid_entry_is_kept(self):
        body = {"id_evento": "Q1", "canal": "Meta", "email": "q1@novo", "horario": "10:00"}
        with self.assertRaises(ValidationError) as failure:
            Event(**body)
        with db() as c:
            contact, reason = quarantine(c, body, failure.exception.errors())
            self.assertEqual(quarantine(c, body, failure.exception.errors())[0], contact)
        self.assertIn("empresa_dominio: ausente", reason)
        self.assertIn("email: inválido", reason)
        item = next(q for q in snapshot("webhook")["quarantine"] if q["contact"] == contact)
        self.assertEqual(item["deliveries"], 2)
        self.assertIn("q1@novo", item["payload"])
        with db() as c:
            c.execute("UPDATE quarantine SET due_at=now() WHERE '#'||id=%s", (contact,))
        sweep()
        self.assertEqual(self.alerts(contact), ["Revisão vencida"])
        resolve("webhook", Resolution(contact=contact, note="Contato corrigido"))
        item = next(q for q in snapshot("webhook")["quarantine"] if q["contact"] == contact)
        self.assertIsNotNone(item["resolved_at"])
        self.assertEqual(snapshot("demo")["quarantine"], [])
        with db() as c:
            broken = [{"loc": ("body", 13), "type": "json_invalid"}]
            self.assertIn("corpo: inválido", quarantine(c, '{"id":', broken)[1])

    def test_quarantine_flags_truncation_and_hashes_full_payload(self):
        with db() as c:
            a, reason = quarantine(c, "x" * 9000, [])
            b, _ = quarantine(c, "x" * 9000 + "y", [])
        self.assertNotEqual(a, b)
        self.assertIn("truncado", reason)
        items = {q["contact"]: q for q in snapshot("webhook")["quarantine"]}
        self.assertEqual(len(items[a]["payload"]), 8000)

    def test_extra_field_does_not_lose_lead(self):
        self.assertEqual(Event(**rows("events")[0], form_id="123").id_evento, "E01")

    def test_unexpected_error_is_visible_and_ends_in_review(self):
        run = self.batch("normal")
        with (
            patch.object(worker, "enrich", side_effect=KeyError("etapa")),
            self.assertLogs(level="ERROR") as logs,
        ):
            for _ in range(60):
                with db() as c:
                    c.execute(
                        "UPDATE leads SET next_try=now() WHERE run_id=%s AND state='retry'", (run,)
                    )
                if not step(run):
                    break
        self.assertIn("Traceback", logs.output[0])
        self.assertIn("evento E02", logs.output[0])
        s = snapshot(run)
        for l in s["leads"]:
            if l["eligible"]:
                self.assertEqual((l["state"], l["attempts"]), ("review", 3))
                self.assertTrue(l["on_time"])
        detail = next(t["detail"] for t in s["trace"] if t["kind"] == "Falha no worker")
        self.assertRegex(detail, r"KeyError em worker\.py:\d+ \(process\)")

    def test_enrichment_cascade(self):
        leads = {l["first_event"]: l for l in self.finish("demo")["leads"]}
        ready = {i for i, l in leads.items() if l["state"] == "ready"}
        self.assertEqual(ready, {"E02", "E06", "E09", "E10", "E13", "E14"})
        self.assertTrue(all(leads[i]["porte"] and leads[i]["segmento"] for i in ready))
        self.assertEqual(leads["E02"]["provider"], "Cadastro A")
        self.assertEqual(leads["E10"]["provider"], "Cadastro B")
        self.assertEqual(leads["E14"]["provider"], "Cadastro A + Cadastro B")
        self.assertEqual((leads["E14"]["porte"], leads["E14"]["segmento"]), ("Grande", "Energia"))

    def test_missing_profile_never_reaches_agent(self):
        run = self.batch("429")
        with patch.object(worker, "triage", wraps=worker.triage) as agent:
            leads = {l["first_event"]: l for l in self.finish(run)["leads"]}
        ready = {i for i, l in leads.items() if l["state"] == "ready"}
        self.assertEqual(ready, {"E02", "E06", "E10"})
        for i in ("E09", "E13", "E14"):
            self.assertEqual(leads[i]["state"], "review")
            self.assertIn("Sem porte", leads[i]["review"])
            self.assertIsNone(leads[i]["agent"])
        for call in agent.call_args_list:
            self.assertTrue(call.args[0]["porte"] and call.args[0]["segmento"])

    def test_same_person_in_both_pipelines(self):
        def crm(*values):
            with db() as c:
                c.cursor().executemany("INSERT INTO crm VALUES (%s,%s,%s,'Novo','')", values)

        def clean():
            with db() as c:
                c.execute("DELETE FROM crm WHERE lead_id LIKE 'T%'")

        self.addCleanup(clean)
        crm(
            ("T1", "duo@doisfunis.example", "Key Accounts"),
            ("T2", " DUO@doisfunis.example", "Pipe Imobiliária"),
            ("T3", "ana@colegas.example", "Key Accounts"),
            ("T4", "rui@colegas.example", "Pipe Imobiliária"),
            ("T5", "eva@repetida.example", "Key Accounts"),
            ("T6", "eva@repetida.example", "Key Accounts"),
        )
        for name, domain in (("duo", "doisfunis"), ("ana", "colegas"), ("eva", "repetida")):
            self.receive(
                "F" + name, email=f"{name}@{domain}.example", empresa_dominio=domain + ".example"
            )
        s = snapshot("webhook")
        lead = next(l for l in s["leads"] if l["contact"] == "duo@doisfunis.example")
        self.assertEqual((lead["state"], lead["eligible"]), ("review", False))
        self.assertIn("dois funis", lead["review"])
        self.assertIsNone(lead["sent_at"])
        accounts = {a["domain"]: a for a in s["accounts"]}
        self.assertIn("Pessoa nos dois funis", accounts["doisfunis.example"]["quality_flags"])
        self.assertNotIn("Pessoa nos dois funis", accounts["colegas.example"]["quality_flags"])
        self.assertEqual(accounts["colegas.example"]["coverage"], "Fora da planilha")
        self.assertIn("Revisar duplicidade", accounts["repetida.example"]["quality_flags"])

    def test_coverage_and_quality_are_independent(self):
        accounts = {a["domain"]: a for a in snapshot("demo")["accounts"]}
        self.assertEqual(sum(a["coverage"] == "Nas três bases" for a in accounts.values()), 9)
        for prefix, flag in (
            ("delta", "CRM sem origem"),
            ("eta", "CRM sem origem"),
            ("alfa", "Evento sem e-mail"),
            ("zeta", "Evento sem e-mail"),
        ):
            account = accounts[prefix + "exemplo.com.br"]
            self.assertEqual(account["coverage"], "Nas três bases")
            self.assertIn(flag, account["quality_flags"])
        self.assertIn("UTM incompleta", accounts["zetaexemplo.com.br"]["quality_flags"])
        self.assertIn("Revisar duplicidade", accounts["exemploimob.com.br"]["quality_flags"])
        self.assertEqual(accounts["kappaexemplo.com.br"]["quality_flags"], [])

    def test_sheet_distinguishes_colleagues(self):
        with db() as c:

            def flags():
                return next(
                    a["quality_flags"]
                    for a in c.execute(SQL).fetchall()
                    if a["domain"] == "equipe.example"
                )

            c.execute("""INSERT INTO sheet VALUES
                      (101,'a@equipe.example','Key Accounts','Novo'),
                      (102,'b@equipe.example','Key Accounts','Novo')""")
            self.assertNotIn("Revisar duplicidade", flags())
            c.execute("INSERT INTO sheet VALUES (103,' A@equipe.example ','Key Accounts','Novo')")
            self.assertIn("Revisar duplicidade", flags())
            c.rollback()

    def test_review_reasons_and_legacy_history(self):
        run = self.batch("sla")
        s = self.finish(run)
        multi = {l["first_event"]: l for l in s["leads"] if len(l["review_reasons"] or []) > 1}
        self.assertEqual(set(multi), {"E04", "E11", "E16", "E18", "E20"})
        for lead in multi.values():
            self.assertEqual(
                lead["review_reasons"], ["Conferir atendimento em risco de atraso.", lead["reason"]]
            )
        carla = multi["E04"]
        key = (run, carla["contact"])
        with db() as c:
            review(c, key, carla["reason"])
        history = [
            t for t in snapshot(run)["trace"] if t["kind"] == "Revisão" and t["contact"] == key[1]
        ]
        self.assertEqual(len(history), 2)
        resolve(run, Resolution(contact=key[1], note="Conferido manualmente"))
        with db() as c:
            c.execute("UPDATE reviews SET reasons=NULL WHERE run_id=%s AND contact=%s", key)
        init()
        restored = next(l for l in snapshot(run)["leads"] if l["contact"] == key[1])
        self.assertEqual(restored["review_reasons"], carla["review_reasons"])
        self.assertIsNotNone(restored["resolved_at"])
        self.assertEqual(restored["note"], "Conferido manualmente")

    def test_second_touch_preserves_initial_signals(self):
        run = uuid4().hex
        with db() as c:
            c.execute("INSERT INTO runs(id,scenario) VALUES (%s,'normal')", (run,))
            for i in (1, 4):
                ingest(c, run, Event(**rows("events")[i]))
        with patch.object(worker, "triage", wraps=worker.triage) as agent:
            s = self.finish(run)
        agent.assert_called_once()
        signals = agent.call_args.args[0]
        self.assertEqual((signals["canal"], signals["utm_completa"]), ("Meta", False))
        self.assertEqual(
            [(e["id_evento"], e["utm_campaign"]) for e in s["events"]],
            [("E02", ""), ("E05", "meta_b2b")],
        )
        self.assertEqual([l["first_event"] for l in s["leads"]], ["E02"])
        self.assertEqual(sum(t["kind"] == "Resposta" for t in s["trace"]), 1)

    def test_conflict_overrides_triage_but_preserves_receipt(self):
        first = Event(**rows("events")[1])
        conflict = Event(**rows("events")[4]).model_copy(
            update={"empresa_dominio": "outra.example"}
        )
        for state in ("pending", "working", "retry", "ready"):
            with self.subTest(state=state):
                run = uuid4().hex
                with db() as c:
                    c.execute(
                        "INSERT INTO runs(id,scenario) VALUES (%s,%s)",
                        (run, "429" if state == "retry" else "normal"),
                    )
                    ingest(c, run, first)
                if state != "pending":
                    job = claim(run)
                    if state != "working":
                        process(job)
                before = self.lead(first.email, run)
                self.assertEqual(before["state"], state)
                with db() as c:
                    self.assertEqual(ingest(c, run, conflict), "review")
                    self.assertEqual(ingest(c, run, conflict), "replay")
                if state == "working":
                    process(job)
                self.assertIsNone(claim(run))
                with db() as c:
                    self.assertEqual(
                        ingest(c, run, first.model_copy(update={"id_evento": "later"})), "touch"
                    )
                after = self.lead(first.email, run)
                self.assertEqual(after["state"], "review")
                self.assertIn("Domínio", after["review"])
                self.assertIsNone(after["verdict"])
                self.assertGreater(after["lease"], before["lease"])
                for field in ("first_event", "eligible", "received_at", "due_at", "sent_at"):
                    self.assertEqual(after[field], before[field])
                s = snapshot(run)
                self.assertEqual(len(s["events"]), 3)
                self.assertEqual(sum(t["kind"] == "Resposta" for t in s["trace"]), 1)

    def test_conflict_reopens_only_on_new_event(self):
        contact = self.receive("T100")
        event = Event(
            **{
                **rows("events")[1],
                "email": contact,
                "id_evento": "T101",
                "empresa_dominio": "outra.example",
            }
        )
        self.assertEqual(webhook(event)["result"], "review")
        resolve("webhook", Resolution(contact=contact, note="Conferido"))
        self.assertEqual(webhook(event)["result"], "replay")
        self.assertIsNotNone(self.lead(contact)["resolved_at"])
        self.assertEqual(
            webhook(event.model_copy(update={"id_evento": "T102"}))["result"], "review"
        )
        lead = self.lead(contact)
        self.assertIsNone(lead["resolved_at"])
        self.assertEqual(lead["review_reasons"], [lead["reason"]])

    def test_later_crm_block_wins_over_worker_and_subsequent_touches(self):
        run = self.batch("normal")
        job = claim(run)
        e = Event(**rows("events")[1])
        self.assertEqual(job["contact"], e.email)
        with db() as c:
            c.execute("UPDATE crm SET estagio='Descartado' WHERE email=%s", (e.email,))
            self.assertEqual(
                ingest(c, run, e.model_copy(update={"id_evento": "discard"})), "blocked"
            )
            c.execute("UPDATE crm SET estagio='Novo' WHERE email=%s", (e.email,))
            ingest(
                c,
                run,
                e.model_copy(update={"id_evento": "conflict", "empresa_dominio": "outra.example"}),
            )
        process(job)
        lead = self.lead(e.email, run)
        self.assertEqual((lead["state"], lead["stage"]), ("blocked", "Descartado"))
        self.assertIsNone(lead["verdict"])
        self.assertIsNotNone(lead["sent_at"])

    def test_replay_ignores_email_case(self):
        run = self.batch("normal")
        event = Event(**rows("events")[1])
        with db() as c:
            upper = event.model_copy(update={"email": event.email.upper()})
            self.assertEqual(ingest(c, run, upper), "replay")
            with self.assertRaises(Collision):
                ingest(c, run, event.model_copy(update={"email": "outro@betaexemplo.com.br"}))

    def test_alert_delivery_retries_without_loss(self):
        received, replies = [], [500]

        class Channel(BaseHTTPRequestHandler):
            def do_POST(self):
                body = self.rfile.read(int(self.headers["Content-Length"]))
                code = replies.pop() if replies else 204
                if code == 204:
                    received.extend(Alerts.model_validate_json(body).alertas)
                self.send_response(code)
                self.end_headers()

            def log_message(self, *args):
                pass

        server = HTTPServer(("127.0.0.1", 0), Channel)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        url = f"http://127.0.0.1:{server.server_port}"
        run = self.batch("sla")
        with self.assertRaises(HTTPError):
            dispatch(url)
        self.assertTrue(all(t["delivered_at"] is None for t in snapshot(run)["trace"]))
        while dispatch(url):
            pass
        mine = [a for a in received if a.lote == run]
        self.assertEqual(len(mine), 11)
        self.assertEqual({a.tipo for a in mine}, {"Alerta SLA"})
        self.assertEqual(len({a.id for a in received}), len(received))
        self.assertNotIn("@", json.dumps([a.model_dump() for a in received]))
        self.finish(run)
