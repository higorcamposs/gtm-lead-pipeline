"""Testes no mesmo PostgreSQL, em schema efêmero separado das demonstrações."""

import os
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch
from uuid import uuid4

from psycopg import sql

from app import worker
from app.api import snapshot, webhook
from app.core import Collision, Event, db, ingest, init, rows, seed
from app.worker import claim, process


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
            {a["domain"] for a in s["accounts"] if a["status"] == "Fora do CRM"},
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
        self.assertEqual(len(snapshot("webhook")["leads"]), 1)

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
                        self.assertEqual(l["provider"], "Planilha da operação")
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
        from urllib.error import HTTPError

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
