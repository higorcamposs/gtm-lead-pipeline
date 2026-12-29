"use strict";
const $ = (id) => document.getElementById(id);
const paths = {
  home: "M3 3h7v7H3zM14 3h7v7h-7zM3 14h7v7H3zM14 14h7v7h-7z",
  board: "M3 4h18v16H3zM9 4v16M15 4v16M6 8v4M12 8v7M18 8v2",
  pulse: "M2 12h5l3-9 4 18 3-9h5",
  match: "M4 7h16l-4-4m4 14H4l4 4M3 3v8m18 2v8",
  lab: "M9 3h6m-5 0v6L4 19q-1 2 2 2h12q3 0 2-2L14 9V3M8 14h8",
  clock: "M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0M12 7v5l3 2",
  people: "M15 21v-2a6 5 0 0 0-12 0v2M13 7a4 4 0 1 1-8 0 4 4 0 0 1 8 0M17 4a4 4 0 0 1 0 7m1 4q4 1 3 6",
  alert: "M12 3 2 21h20L12 3Zm0 6v5m0 3v.2",
  arrow: "m9 6 6 6-6 6",
  play: "M6 4v16l13-8Z",
  close: "m6 6 12 12M6 18 18 6",
  refresh: "M20 4v6h-6M4 20v-6h6M20 10a8 8 0 0 0-15-2M4 14a8 8 0 0 0 15 2",
  inbox: "M3 12 6 4h12l3 8v8H3v-8Zm0 0h5l2 3h4l2-3h5",
};
const icon = (x, n = 18) =>
  `<svg width="${n}" height="${n}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="${paths[x]}"/></svg>`;
const pages = {
  home: ["Visão geral", "Captação, qualidade dos dados e tempo de resposta."],
  board: ["Pipeline", "Contatos por etapa do CRM e situação da triagem."],
  inbox: ["Revisão humana", "Investigue os casos sinalizados antes de qualquer ação comercial."],
  pulse: ["Observabilidade", "Tentativas de enriquecimento, execução do agente e alertas."],
  match: ["Reconciliação", "Compare as três fontes por domínio, sem fundir pessoas."],
  lab: ["Laboratório", "Cada simulação cria um lote separado com os 20 eventos originais."],
};
const cases = {
  normal: ["Cenário original", "E06 e E11 recebem HTTP 429 na primeira tentativa. Confira o retorno à fila."],
  duplicate: [
    "Entrega duplicada",
    "Reenvie todos os IDs. Confira que não surgem contatos ou recibos adicionais.",
  ],
  429: [
    "HTTP 429 persistente",
    "A fonte primária falha três vezes. O processo recorre à segunda fonte e envia para revisão quem ficar sem perfil.",
  ],
  down: [
    "Agente indisponível",
    "Force um timeout. A confirmação permanece registrada e o caso segue para revisão.",
  ],
  invalid: [
    "Decisão inválida",
    "O agente tenta enviar uma mensagem. O contrato rejeita a ação e gera alerta.",
  ],
  sla: [
    "SLA em risco",
    "Avance o relógio virtual para 12 minutos. Acione a confirmação de contingência e a revisão.",
  ],
  webhook: ["Webhooks", "Recebidos via POST /webhook"],
};
const colors = ["#6657e8", "#1ab59c", "#f6ac4a", "#5b94ec"];
const types = ["violet", "green", "orange", "blue"];
const channels = ["LP", "Meta", "WhatsApp", "App"];
const escapeMap = { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" };
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (x) => escapeMap[x]);
const pill = (s, c = "gray") => `<span class="pill ${c}">${esc(s)}</span>`;
const dot = (i) => `<i class="dot" style="background:${colors[i]}"></i>`;
const line = (label, val) =>
  `<div class="row"><span class="muted">${esc(label)}</span><span>${esc(val ?? "—")}</span></div>`;
const status = (l) =>
  l.state === "blocked"
    ? pill(l.review && !l.resolved_at ? "Bloqueado · Revisão humana" : "Bloqueado")
    : l.resolved_at
      ? pill("Revisado", "blue")
      : l.review
        ? pill("Revisão humana", "orange")
        : {
            ready: pill("Triagem concluída", "green"),
            retry: pill("Nova tentativa", "orange"),
          }[l.state] || pill("Processando", "violet");
const metric = (title, val, sub, ic, i) =>
  `<div class="card metric"><div class="split">${esc(title)}<span class="tile ${types[i]}">${icon(ic)}</span></div><strong>${esc(val)}</strong><small>${esc(sub)}</small></div>`;
const table = (titles, body) =>
  `<div class="scroll"><table><thead><tr>${titles.map((t) => `<th>${esc(t)}</th>`).join("")}</tr></thead><tbody>${body || `<tr><td class="empty" colspan="${titles.length}">Nenhum registro neste filtro.</td></tr>`}</tbody></table></div>`;
const clock = (stamp) => new Date(stamp).toLocaleTimeString("pt-BR");
const timeOf = (e) => e.horario.slice(0, 5);
const option = (id, label, current) =>
  `<option value="${esc(id)}" ${current === id ? "selected" : ""}>${esc(label)}</option>`;
const pending = (l) => ["pending", "working", "retry"].includes(l.state);
const openReview = (l) => l.review && !l.resolved_at;
const deliveryCount = (d) => d.quarantine.reduce((n, q) => n + q.deliveries, 0);
const sentCount = (d) => d.trace.filter((t) => t.delivered_at).length;
const openCount = () =>
  data.leads.filter(openReview).length + data.quarantine.filter((q) => !q.resolved_at).length;
const reviewForm = `<form id="resolve"><input required minlength="3" maxlength="300" placeholder="Justificativa da revisão" aria-label="Justificativa"><button class="primary">Concluir sem enviar mensagem</button></form>`;
const pageName = () => (Object.hasOwn(pages, location.hash.slice(1)) ? location.hash.slice(1) : "home");
let run = new URLSearchParams(location.search).get("run") || "demo",
  data,
  busy = false,
  selected = null;
let filter = "",
  pipeline = "",
  search = "",
  layout = "Quadro",
  alerts = false;
const eventsFor = (l) => data.events.filter((e) => e.contact === l.contact);
const pretty = (l) =>
  l.contact.startsWith("?")
    ? "Sem identificação"
    : l.contact.split("@")[0].replace(/^./, (c) => c.toUpperCase());
const person = (l) =>
  `<div class="name"><span class="avatar ${types[data.leads.indexOf(l) % 4]}">${esc(l.contact.startsWith("?") ? "?" : pretty(l)[0])}</span><div><b>${esc(pretty(l))}</b><small>${esc(eventsFor(l)[0].empresa_dominio)}</small></div></div>`;
const keyed = (l) => `data-key="${esc(l.contact)}" tabindex="0"`;
const jump = (pg, label) =>
  `<button class="link" data-page="${pg}">${esc(label)} ${icon("arrow", 15)}</button>`;
const sla = (l) =>
  !l.eligible
    ? "Não elegível"
    : l.sent_at
      ? l.delay >= 60
        ? Math.floor(l.delay / 60) + " min"
        : l.delay < 1
          ? "< 1 s"
          : Math.round(l.delay) + " s"
      : "Sem recibo";

function chart() {
  const ev = data.events,
    ticks = [0, 1, 2, 3, 4, 5, 6],
    max = Math.max(4, Math.ceil(ev.length / 4) * 4);
  const mins = (e) => Number(e.horario.slice(0, 2)) * 60 + Number(e.horario.slice(3, 5));
  const start = ev.length ? Math.floor(mins(ev[0]) / 60) * 60 : 0;
  const end = ev.length ? Math.ceil((mins(ev.at(-1)) + 1) / 60) * 60 : 60;
  const x = (m) => 34 + ((m - start) / (end - start)) * 510,
    y = (n) => 178 - (163 * n) / max;
  const grid = ticks
    .slice(0, 5)
    .map(
      (i) =>
        `<path d="M34 ${y((i * max) / 4)}H544" stroke="#e8ebf3" stroke-dasharray="4 4"/><text x="23" y="${y((i * max) / 4) + 4}" text-anchor="end">${(i * max) / 4}</text>`,
    )
    .join("");
  const labels = ticks
    .map((i) => {
      const m = start + ((end - start) * i) / 6;
      return `<text x="${x(m)}" y="201" text-anchor="middle">${String(Math.floor(m / 60)).padStart(2, "0")}:${String(m % 60).padStart(2, "0")}</text>`;
    })
    .join("");
  const series = [0, 1]
    .map((k) => {
      let points = "M34 178",
        seen = new Set();
      const dots = ev
        .map((e, i) => {
          if (e.email) seen.add(e.contact);
          const n = k ? seen.size : i + 1;
          points += ` L${x(mins(e))} ${y(n)}`;
          return `<circle fill="${colors[k]}" stroke="#fff" stroke-width="1" cx="${x(mins(e))}" cy="${y(n)}" r="3"><title>${timeOf(e)} · ${esc(e.id_evento)} · ${n}</title></circle>`;
        })
        .join("");
      points += ` H544`;
      return `<path fill="url(#area${k})" d="${points}V178H34Z"/><path d="${points}" fill="none" stroke="${colors[k]}" stroke-width="2.6" stroke-linejoin="round"/>${dots}`;
    })
    .join("");
  const gradients = colors
    .slice(0, 2)
    .map(
      (c, i) =>
        `<linearGradient id="area${i}" x2="0" y2="1"><stop stop-color="${c}" stop-opacity=".15"/><stop offset="1" stop-color="${c}" stop-opacity=".01"/></linearGradient>`,
    )
    .join("");
  return `<div class="card pad"><div class="split"><h2>Captação acumulada</h2>${pill("Por horário")}</div><div class="legend"><span>${dot(0)}Eventos</span><span>${dot(1)}Contatos únicos</span></div><svg class="chart" viewBox="0 0 572 211" role="img" aria-label="Eventos e e-mails únicos acumulados" font-size="12" fill="#77809a"><defs>${gradients}</defs>${grid}${labels}${series}</svg></div>`;
}

function donut() {
  const counts = channels.map((ch) => data.events.filter((e) => e.canal === ch).length);
  let offset = 0;
  const slices = counts
    .map((n, i) => {
      let a = (n * 100) / (data.events.length || 1);
      const circle = `<circle cx="60" cy="60" r="49" fill="none" stroke="${colors[i]}" stroke-width="14" pathLength="100" stroke-dasharray="${Math.max(0, a - 0.7)} 100" stroke-dashoffset="${-offset}"/>`;
      offset += a;
      return circle;
    })
    .join("");
  return `<div class="card pad"><h2>Origem dos eventos</h2><p>Distribuição por canal de entrada</p><div class="donutarea"><div class="ring"><svg viewBox="0 0 120 120" style="transform:rotate(-90deg)">${slices}</svg><div><strong>${data.events.length}</strong><small>eventos</small></div></div><div class="channels">${counts.map((v, i) => `<div class="row"><span>${dot(i)}${channels[i]}</span><b>${v}</b><span class="muted">${Math.round((100 * v) / (data.events.length || 1))}%</span></div>`).join("")}</div></div></div>`;
}

function leadTable(leads) {
  return table(
    ["Contato", "Último canal", "Funil", "Triagem", "Resposta", "Último toque", ""],
    leads
      .map((l) => {
        const e = eventsFor(l).at(-1);
        return `<tr ${keyed(l)}><td>${person(l)}</td><td>${dot(channels.indexOf(e.canal))}${e.canal}</td><td>${esc(l.funil)}</td><td>${status(l)}</td><td>${sla(l)}</td><td>${timeOf(e)} · ${esc(e.id_evento)}</td><td>${icon("arrow", 15)}</td></tr>`;
      })
      .join(""),
  );
}

function home() {
  const { events, leads } = data,
    eligible = leads.filter((l) => l.eligible),
    answered = eligible.filter((l) => l.on_time).length;
  const reviewInfo =
    run === "webhook"
      ? data.quarantine.filter((q) => !q.resolved_at).length + " em quarentena"
      : events.filter((e) => !e.email).length + " eventos sem e-mail";
  const recent = [...leads].sort(
    (a, b) => data.events.indexOf(eventsFor(b).at(-1)) - data.events.indexOf(eventsFor(a).at(-1)),
  );
  return `<div class="grid">
 ${metric("Eventos recebidos", events.length, channels.filter((x) => events.some((e) => e.canal === x)).length + " canais ativos", "pulse", 0)}
 ${metric("Contatos únicos", leads.filter((l) => !l.contact.startsWith("?")).length, events.length - leads.length + " toques adicionais", "people", 3)}
 ${metric("1ª resposta em 15 min", eligible.length ? Math.round((answered / eligible.length) * 100) + "%" : "—", answered + " de " + eligible.length + " elegíveis no prazo", "clock", 1)}
 ${metric("Revisão humana", openCount(), reviewInfo, "inbox", 2)}
 </div><div class="grid charts">${chart()}${donut()}</div><div class="card"><div class="split bar"><h2>Atividade recente</h2>${jump("board", "Ver pipeline")}</div>${leadTable(recent.slice(0, 6))}</div><p>O SLA mede a confirmação simulada por contato elegível. A revisão humana tem prazo interno separado.</p>`;
}
function reviewReasons(lead) {
  const reasons = lead.review_reasons || [lead.review];
  if (reasons.length === 1) return esc(reasons[0]);
  return `<ul class="reasons">${reasons.map((reason) => `<li>${esc(reason)}</li>`).join("")}</ul>`;
}

function board(reviews = false) {
  const list = data.leads.filter(
    (l) =>
      (!reviews || l.review) &&
      (!pipeline || l.funil === pipeline) &&
      (!filter ||
        (filter === "open" && openReview(l)) ||
        (filter === "done" && l.resolved_at) ||
        filter === l.state) &&
      eventsFor(l).some((e) =>
        [l.contact, e.id_evento, e.empresa_dominio, e.canal]
          .join(" ")
          .toLowerCase()
          .includes(search.toLowerCase()),
      ),
  );
  const filters = reviews
    ? { open: "Pendentes", done: "Revisados" }
    : { open: "Revisão humana", blocked: "Bloqueados", ready: "Triagem concluída" };
  const controls = `<div class="filters"><input type="search" id="search" placeholder="Buscar contato, domínio, canal ou ID" aria-label="Buscar" value="${esc(search)}"><select id="pipeline" aria-label="Funil">${option("", "Todos os funis", pipeline)}${[...new Set(data.leads.map((l) => l.funil))].map((k) => option(k, k, pipeline)).join("")}</select><select id="filter" aria-label="Situação">${option("", "Todas as situações", filter)}${Object.entries(
    filters,
  )
    .map(([k, v]) => option(k, v, filter))
    .join(
      "",
    )}</select>${reviews ? "" : `<button id="layout">${layout === "Quadro" ? "Ver tabela" : "Ver quadro"}</button>`}</div>`;
  const held = data.quarantine.filter(
    (q) =>
      (!filter || (filter === "open") === !q.resolved_at) &&
      [q.contact, q.payload, q.reason].join(" ").toLowerCase().includes(search.toLowerCase()),
  );
  const heldCard =
    !pipeline && data.quarantine.length
      ? `<div class="card held"><div class="bar"><h2>Entradas em quarentena</h2><p>Entradas inválidas. A prévia guarda até 8.000 caracteres por entrada.</p></div>${table(["Entrada", "Motivo", "Recebida", "Situação", ""], held.map((q) => `<tr ${keyed(q)}><td><b>${esc(q.contact)}</b></td><td class="wrap">${esc(q.reason)}</td><td>${clock(q.received_at)}</td><td>${q.resolved_at ? pill("Revisado", "blue") : pill("Quarentena", "orange")}</td><td>${icon("arrow")}</td></tr>`).join(""))}</div>`
      : "";
  if (reviews)
    return (
      controls +
      `<div class="card">${table(["Contato", "Motivos da revisão", "Situação", ""], list.map((l) => `<tr ${keyed(l)}><td>${person(l)}</td><td class="wrap">${reviewReasons(l)}${run === "webhook" && openReview(l) ? `<small>Revisar até ${clock(l.due_at)}</small>` : ""}</td><td>${status(l)}</td><td>${icon("arrow")}</td></tr>`).join(""))}</div>` +
      heldCard
    );
  if (layout === "Tabela") return controls + `<div class="card">${leadTable(list)}</div>`;
  return (
    controls +
    `<div class="kanban">${[
      ["A validar", ["Identificação", "Sem CRM", "Conflito"]],
      ["Novo", ["Novo"]],
      ["Em avanço", ["Qualificado", "Reunião agendada"]],
      ["Descartado", ["Descartado"]],
    ]
      .map(([name, stages], i) => {
        const group = list.filter((l) => stages.includes(l.stage));
        return `<div class="col"><h3 class="split"><span>${dot(i)}${name}</span>${pill(group.length)}</h3>${group.map((l) => `<button ${keyed(l)} class="deal">${esc(pretty(l))} · ${esc(l.first_event)}<small>${esc(eventsFor(l)[0].empresa_dominio)}<br>${esc(l.stage)} · ${esc(l.funil)}</small>${status(l)}</button>`).join("")}</div>`;
      })
      .join("")}</div>`
  );
}

function pulse() {
  const { leads, trace } = data,
    measured = leads.filter((l) => l.latency_ms != null),
    usage = leads.filter((l) => l.tokens != null);
  const items = trace.filter((t) => !alerts || t.alert);
  return `<div class="grid">
 ${metric("Execuções do agente", measured.length, data.mode === "mock" ? "Modo simulado" : "GLM configurado", "pulse", 0)}
 ${metric("Latência média", measured.length ? Math.round(measured.reduce((s, l) => s + l.latency_ms, 0) / measured.length) + " ms" : "—", "Somente triagem", "clock", 3)}
 ${metric("Tokens reportados", usage.length ? usage.reduce((s, l) => s + l.tokens, 0).toLocaleString("pt-BR") : "—", "Uso informado pelo modelo", "board", 1)}
 ${metric("Novas tentativas", trace.filter((t) => t.kind === "Retry").length, trace.filter((t) => t.alert).length + " alertas, " + sentCount(data) + " enviados", "alert", 2)}
 </div><div class="card"><div class="split bar"><h2>Registro de execução</h2><button id="alerts">${alerts ? "Ver todos" : "Só alertas"}</button></div>
 ${table(["Execução local", "Contato", "Etapa", "Detalhe", "Canal de alerta"], items.map((t) => `<tr ${t.contact ? `data-key="${esc(t.contact)}" tabindex="0"` : ""}><td>${clock(t.created_at)}</td><td>${esc(t.contact || "Lote")}</td><td>${pill(t.kind, t.alert ? "orange" : "blue")}</td><td class="wrap">${esc(t.detail)}</td><td>${t.delivered_at ? pill("Enviado", "green") : "—"}</td></tr>`).join(""))}</div>`;
}

function coverage(r) {
  return pill(r.coverage, r.coverage === "Nas três bases" ? "blue" : "gray");
}

function quality(r) {
  const flags = r.quality_flags;
  return `<div class="quality">${
    flags.length ? flags.map((flag) => pill(flag, "orange")).join("") : pill("Sem alertas", "green")
  }</div>`;
}

function accountRow(r, i) {
  return `<tr>
    <td><button class="link" data-domain="${i}">${esc(r.domain)}</button><small>${esc(r.pipelines || r.sheet_pipelines || "A definir")}</small></td>
    <td>${coverage(r)}</td><td>${quality(r)}</td>
    <td>${r.events}<small>${esc(r.ids)}</small></td>
    <td class="wrap">${esc(r.stages || "—")}</td>
    <td class="wrap">${esc(r.statuses || "—")}</td>
  </tr>`;
}

function match() {
  const a = data.accounts,
    n = (k) => a.reduce((s, r) => s + Number(r[k]), 0),
    crm = n("crm"),
    sheet = n("sheet");
  return `<div class="grid">${metric("Domínios de entrada", a.filter((r) => r.events).length, n("partial_utm") + " eventos com UTM incompleta", "pulse", 0)}
 ${metric("Registros no CRM", crm, a.filter((r) => r.crm).length + " domínios únicos", "people", 3)}
 ${metric("Linhas na planilha", sheet, a.filter((r) => r.sheet).length + " domínios únicos", "board", 1)}
 ${metric("Diferença bruta", crm ? Math.round(((sheet - crm) / crm) * 100) + "%" : "—", "(planilha − CRM) / CRM", "match", 2)}</div>
 <div class="card accounts"><div class="bar"><h2>Conferência por conta</h2><p>Cobertura indica onde a conta aparece. Qualidade destaca pendências nas fontes disponíveis. Compare os estágios nas colunas do CRM e da planilha.</p></div>
 ${table(["Domínio", "Cobertura", "Qualidade dos dados", "Eventos", "CRM", "Planilha"], a.map(accountRow).join(""))}</div>`;
}

function lab() {
  return `<div class="grid lab">${Object.entries(cases)
    .filter(([k]) => k !== "webhook")
    .map(
      ([k, [name, desc]], i) =>
        `<div class="card pad"><span class="tile ${types[i % 4]}">${icon(["alert", "play", "match", "pulse", "board", "clock"][i])}</span><h2>${name}</h2><p>${desc}</p><button data-demo="${k}">${icon("play", 15)} Executar cenário</button></div>`,
    )
    .join(
      "",
    )}</div><div class="card pad"><h2>Sobre os relógios</h2><p>O laboratório usa o horário do evento e um relógio virtual para a resposta. A fila, as tentativas e a latência são medidas durante a execução local. Nenhuma mensagem é enviada a pessoas reais.</p></div>`;
}

function drawer(title, body) {
  const el = $("drawer");
  el.innerHTML = `<div class="split"><h2>${esc(title)}</h2><button id="close" aria-label="Fechar" class="icon">${icon("close")}</button></div>${body}`;
  if (!el.open) el.showModal();
  el.scrollTop = 0;
}
function domain(i) {
  const r = data.accounts[i],
    leads = data.leads.filter((l) => eventsFor(l).some((e) => e.empresa_dominio === r.domain));
  drawer(
    r.domain,
    `<h3>Cobertura</h3>${coverage(r)}<h3>Qualidade dos dados</h3>${quality(r)}
    ${line("Eventos sem e-mail", r.unidentified)}${line("CRM", r.stages)}${line("Operação", r.statuses)}${line("Eventos", r.ids)}${line("UTM incompleta", r.partial_utm)}${line("Sem origem no CRM", r.no_source)}<h3>Contatos e identidades pendentes</h3>${leads.map((l) => `<button class="deal" ${keyed(l)}>${person(l)}</button>`).join("") || "<p>Sem vínculo de evento neste lote.</p>"}`,
  );
}
function heldDetail(q) {
  selected = q.contact;
  drawer(
    "Entrada " + q.contact,
    `<div class="note orange">${esc(q.reason)}</div>${line("Recebida", clock(q.received_at))}${line("Revisar até", clock(q.due_at))}${line("Entregas", q.deliveries)}<h3>Prévia do conteúdo</h3><p class="raw">${esc(q.payload)}</p><h3>Revisão humana</h3>${q.note ? line("Conclusão", q.note) : reviewForm}`,
  );
}
function detail(key) {
  const held = data.quarantine.find((q) => q.contact === key);
  if (held) return heldDetail(held);
  const l = data.leads.find((x) => x.contact === key);
  if (!l) return;
  selected = key;
  const ev = eventsFor(l),
    touch = (e) =>
      e.canal +
      " · " +
      e.empresa_dominio +
      " · " +
      (e.utm_source || "origem ausente") +
      " / " +
      (e.utm_campaign || "campanha ausente");
  const trail = (a, b) => `<div class="timeline">${esc(a)}<p>${esc(b)}</p></div>`;
  drawer(
    pretty(l),
    `<p>${esc(key)} · ${esc(l.funil)}</p><div class="note ${l.review ? "orange" : "violet"}">${status(l)}${l.review_reasons?.includes(l.reason) ? "" : `<p>${esc(l.reason)}</p>`}</div>
 ${line("Etapa do CRM", l.stage)}${line("Resposta simulada", sla(l))}${l.body ? `<p>${esc(l.body)}</p>` : ""}
 ${line("Porte", l.porte)}${line("Segmento", l.segmento)}${line("Fonte de enriquecimento", l.provider)}${line("Tentativas", l.attempts)}${line("Agente", l.agent)}${l.verdict ? line("Recomendação", l.verdict.action) : ""}
 ${l.review ? `<h3>Motivos da revisão</h3><div>${reviewReasons(l)}</div>${run === "webhook" && openReview(l) ? line("Revisar até", clock(l.due_at)) : ""}${l.note ? line("Conclusão", l.note) : pending(l) ? "<p>Aguardando triagem.</p>" : reviewForm}` : ""}
 <h3>Histórico de atribuição</h3>
 ${ev.length > 1 ? `<p class="touch-info">Entrada inicial · ${esc(l.first_event)}. Cada toque mantém suas UTMs. Um conflito pode suspender a qualificação sem gerar outra resposta.</p>` : ""}${ev.map((e, i) => trail(timeOf(e) + " · " + e.id_evento + (i === 0 ? " · Primeiro toque" : i === ev.length - 1 ? " · Último toque" : ""), touch(e))).join("")}
 <h3>Trilha da execução</h3>${data.trace
   .filter((t) => t.contact === key)
   .reverse()
   .map((t) => trail(clock(t.created_at) + " · " + t.kind, t.detail))
   .join("")}`,
  );
}
const renderers = { home, board, inbox: () => board(true), pulse, match, lab };
function render() {
  const page = pageName(),
    [title, sub] = pages[page];
  const n = openCount();
  $("nav").innerHTML = Object.keys(pages)
    .map(
      (k, i) =>
        `${i === 0 ? "<small>Comercial</small>" : i === 3 ? "<small>Operação</small>" : ""}<button data-page="${k}" class="${page === k ? "active" : ""}">${icon(k)}${pages[k][0]}${k === "inbox" && n ? `<b>${n}</b>` : ""}</button>`,
    )
    .join("");
  $("crumb").innerHTML = "Operação B2B " + icon("arrow", 14) + " <b>" + title + "</b>";
  $("mode").textContent = data.mode === "mock" ? "Agente simulado" : "GLM configurado";
  $("title").textContent = title;
  $("sub").textContent = sub;
  $("batch").innerHTML =
    option("demo", "Demonstração", run) +
    option("webhook", "Webhooks", run) +
    data.batches.map((b) => option(b.id, cases[b.scenario][0] + " · " + clock(b.created_at), run)).join("");
  if ($("batch").value !== run) $("batch").add(new Option("Lote " + run, run, true, true));
  $("notice").textContent = ["demo", "webhook"].includes(run) ? "" : cases[data.batch.scenario].join(" · ");
  $("content").innerHTML = renderers[page]();
}
async function api(path, body) {
  const res = await fetch(
    path,
    body === undefined
      ? {}
      : { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) },
  );
  if (!res.ok) throw Error("Falha HTTP " + res.status + " · " + path.split("/")[1]);
  return res.json();
}
function error(e) {
  $("live").className = "off";
  $("live").textContent = "Erro de leitura";
  $("notice").textContent = e.message + " · Verifique a API e atualize.";
}
async function load(force = false) {
  const id = run;
  try {
    const next = await api("/api/runs/" + encodeURIComponent(id));
    if (run !== id) return;
    const changed =
      force ||
      !data ||
      data.trace[0]?.id !== next.trace[0]?.id ||
      sentCount(data) !== sentCount(next) ||
      deliveryCount(data) !== deliveryCount(next) ||
      data.batch.id !== id;
    data = next;
    const count = data.leads.filter(pending).length;
    $("live").className = "";
    $("live").textContent = count ? count + " em fila" : "Atualizado " + clock(Date.now());
    if (changed) {
      render();
      if (selected && $("drawer").open && !$("resolve")) detail(selected);
    }
  } catch (e) {
    error(e);
  }
}
function choose(id) {
  run = id;
  const u = new URL(location.href);
  u.searchParams.set("run", id);
  history.replaceState(null, "", u);
  load(true);
}
async function replay(name) {
  if (busy) return;
  busy = true;
  $("play").disabled = true;
  try {
    const r = await api("/api/demo/" + name, {});
    if (pageName() === "lab") location.hash = "pulse";
    choose(r.run);
  } catch (e) {
    error(e);
  } finally {
    busy = false;
    $("play").disabled = false;
  }
}
$("play").innerHTML = icon("play", 16) + "Reproduzir 20 eventos";
$("refresh").innerHTML = icon("refresh", 16);
$("drawer").onclose = () => {
  selected = null;
};
$("batch").onchange = (e) => choose(e.target.value);
document.addEventListener("click", (e) => {
  const b = e.target.closest("button,[data-key]");
  if (!b) return;
  if (b.dataset.page) location.hash = b.dataset.page;
  if (b.dataset.key) detail(b.dataset.key);
  if (b.dataset.domain !== undefined) domain(b.dataset.domain);
  if (b.dataset.demo) replay(b.dataset.demo);
  if (b.id === "close") $("drawer").close();
  if (b.id === "refresh") load(true);
  if (b.id === "play") replay("normal");
  if (b.id === "layout") {
    layout = layout === "Quadro" ? "Tabela" : "Quadro";
    render();
  }
  if (b.id === "alerts") {
    alerts = !alerts;
    render();
  }
});
document.addEventListener("keydown", (e) => {
  if (e.key === "Enter" && e.target.matches("tr[data-key]")) detail(e.target.dataset.key);
});
document.addEventListener("change", (e) => {
  if (e.target.id === "pipeline") {
    pipeline = e.target.value;
    render();
  }
  if (e.target.id === "filter") {
    filter = e.target.value;
    render();
  }
});
document.addEventListener("input", (e) => {
  if (e.target.id === "search") {
    search = e.target.value;
    const pos = e.target.selectionStart;
    render();
    $("search").focus();
    $("search").setSelectionRange(pos, pos);
  }
});
document.addEventListener("submit", async (e) => {
  e.preventDefault();
  try {
    await api("/api/" + encodeURIComponent(run) + "/resolve", {
      contact: selected,
      note: e.target.querySelector("input").value,
    });
    $("drawer").close();
    load(true);
  } catch (err) {
    alert(err.message);
  }
});
window.onhashchange = () => {
  pipeline = "";
  search = "";
  filter = pageName() === "inbox" ? "open" : "";
  if (data) render();
  window.scrollTo(0, 0);
};
load(true);
setInterval(() => {
  if (!document.hidden && !busy) load();
}, 2400);
