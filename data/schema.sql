CREATE TABLE IF NOT EXISTS crm (
 lead_id text PRIMARY KEY, email text, funil text, estagio text, origem text
);
CREATE TABLE IF NOT EXISTS sheet (
 linha int PRIMARY KEY, email_ou_dominio text, funil text, situacao text
);
CREATE TABLE IF NOT EXISTS runs (
 id text PRIMARY KEY, scenario text NOT NULL, created_at timestamptz DEFAULT now()
);
CREATE TABLE IF NOT EXISTS events (
 run_id text REFERENCES runs, id_evento text, canal text, email text, empresa_dominio text,
 utm_source text, utm_campaign text, horario time, observacao text, contact text,
 received_at timestamptz NOT NULL, PRIMARY KEY(run_id,id_evento)
);
CREATE INDEX IF NOT EXISTS event_contact ON events(run_id,contact);
CREATE TABLE IF NOT EXISTS leads (
 run_id text, contact text, first_event text, funil text, stage text, state text,
 reason text, eligible boolean, received_at timestamptz, due_at timestamptz,
 attempts int DEFAULT 0, next_try timestamptz DEFAULT now(), lease int DEFAULT 0,
 provider text, agent text, verdict jsonb, latency_ms int, tokens int,
 PRIMARY KEY(run_id,contact), FOREIGN KEY(run_id,first_event) REFERENCES events
);
CREATE INDEX IF NOT EXISTS ready ON leads(next_try) WHERE state IN ('pending','retry','working');
CREATE TABLE IF NOT EXISTS receipts (
 run_id text, contact text, sent_at timestamptz, body text NOT NULL,
 PRIMARY KEY(run_id,contact), FOREIGN KEY(run_id,contact) REFERENCES leads
);
CREATE TABLE IF NOT EXISTS trace (
 id bigserial PRIMARY KEY, run_id text REFERENCES runs, contact text,
 created_at timestamptz DEFAULT clock_timestamp(), kind text, detail text, alert boolean
);
CREATE INDEX IF NOT EXISTS run_trace ON trace(run_id,id);
CREATE TABLE IF NOT EXISTS reviews (
 run_id text, contact text, reason text, created_at timestamptz DEFAULT now(),
 resolved_at timestamptz, note text, PRIMARY KEY(run_id,contact),
 FOREIGN KEY(run_id,contact) REFERENCES leads
);
