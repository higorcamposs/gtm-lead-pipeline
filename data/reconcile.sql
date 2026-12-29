-- PostgreSQL. Uma linha por conta. Agregar antes do JOIN evita multiplicação.
-- Lote original por padrão. O painel informa o lote na sessão.
WITH ev AS (
 SELECT lower(trim(empresa_dominio)) AS domain, count(*) AS events,
        count(DISTINCT nullif(lower(trim(email)),'')) AS people,
        count(*) FILTER (WHERE coalesce(trim(email),'')='') AS unidentified,
        count(*) FILTER (WHERE coalesce(utm_source,'')='' OR coalesce(utm_campaign,'')='') AS partial_utm,
        string_agg(id_evento, ', ' ORDER BY horario,id_evento) AS ids
 FROM events WHERE run_id=coalesce(nullif(current_setting('gtm.run',true),''),'demo')
 GROUP BY 1
), c AS (
 SELECT split_part(lower(trim(email)),'@',2) AS domain, count(*) AS crm,
        count(DISTINCT lower(trim(email))) AS contacts,
        count(DISTINCT (lower(trim(email)),funil)) AS opportunities,
        string_agg(lead_id||' · '||estagio, ', ' ORDER BY lead_id) AS stages,
        string_agg(DISTINCT funil, ', ' ORDER BY funil) AS pipelines,
        count(*) FILTER (WHERE coalesce(origem,'')='') AS no_source
 FROM crm GROUP BY 1
), s AS (
 SELECT regexp_replace(lower(trim(email_ou_dominio)), '^.*@', '') AS domain,
        count(*) AS sheet, string_agg(linha||' · '||situacao, ', ' ORDER BY linha) AS statuses,
        string_agg(DISTINCT funil, ', ' ORDER BY funil) AS sheet_pipelines
 FROM sheet GROUP BY 1
)
SELECT domain, coalesce(events,0) AS events, ids, people, unidentified, partial_utm,
       coalesce(crm,0) AS crm, stages, pipelines, no_source,
       coalesce(sheet,0) AS sheet, statuses, sheet_pipelines,
       -- Mais pares pessoa e funil do que pessoas: alguém está nos dois funis.
       CASE WHEN opportunities>contacts THEN 'Pessoa nos dois funis'
            WHEN events IS NULL THEN 'Sem evento'
            WHEN crm IS NULL AND sheet IS NULL THEN 'Só eventos'
            WHEN crm IS NULL THEN 'Fora do CRM'
            WHEN crm>opportunities OR sheet>1 THEN 'Revisar duplicidade'
            WHEN sheet IS NULL THEN 'Fora da planilha'
            WHEN pipelines<>sheet_pipelines THEN 'Funis distintos'
            ELSE 'Nas três bases' END AS status
FROM ev FULL JOIN c USING(domain) FULL JOIN s USING(domain)
ORDER BY domain;
