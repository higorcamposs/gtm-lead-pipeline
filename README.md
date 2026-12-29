# Fluxo GTM

Pipeline de leads B2B com webhook, triagem, reconciliação por conta e laboratório de falhas. Os 20 eventos, o CRM, a planilha e as fontes de enriquecimento são fictícios. O painel funciona sem credencial e sem enviar mensagens reais.

| Entrega | Onde está |
| --- | --- |
| 1. Diagrama, fonte única da verdade e deduplicação entre os dois funis | [Arquitetura](docs/arquitetura.md) |
| 2. Webhook, idempotência e política de contato | [API](app/api.py) e [regras](app/core.py) |
| 2. Cascata de enriquecimento, retry e triagem por agente | [Worker](app/worker.py) |
| 2. Alerta, prazo de 15 minutos e passagem para uma pessoa | [Monitor](app/monitor.py) |
| 3. Consulta de reconciliação e resultado esperado | [SQL](data/reconcile.sql) e [resultado](docs/resultado.csv) |
| 3. Hipótese de conversão para 30 e 60 dias | [Nota executiva](docs/nota-executiva.md) |
| Verificação | [Testes](tests/test_pipeline.py) |

![Painel da demonstração](docs/painel.png)

## Executar

Requer Docker com Compose v2. A aplicação abre somente na interface local.

```sh
git clone https://github.com/higorcamposs/gtm-lead-pipeline.git
cd gtm-lead-pipeline
docker compose up -d --build --wait
```

Abra [o painel](http://127.0.0.1:8077) ou [a documentação da API](http://127.0.0.1:8077/docs). Aguarde a fila terminar. Use `PORT=8090 docker compose up -d --build --wait` se a porta estiver ocupada. Para interromper, rode `docker compose down`. O histórico fica no volume do projeto. Após atualizar uma instalação existente, clique em **Reproduzir 20 eventos** para criar um lote com as novas regras. Os resultados antigos são preservados.

### Conferir em três minutos

1. Em **Pipeline**, abra João e confira E14 e E19. Ele entrou pelo Meta e voltou pelo Google. A atribuição preserva os dois toques e existe apenas um recibo.
2. Filtre por E17. O descarte no CRM bloqueia uma nova cadência. Em **Reconciliação**, compare C04 e C05 com as linhas 5 e 6 da planilha.
3. Em **Laboratório**, execute o erro 429 persistente. Acompanhe em **Observabilidade** o retorno à fila e o uso da segunda fonte. Ela só cobre três dos seis contatos que se qualificam no cenário original. Os outros três vão para revisão por falta de porte ou segmento. Cada cenário usa um lote próprio.
4. Simule uma resposta inválida do agente. Confira em **Revisão humana** o motivo, o recibo anterior à triagem e a opção de registrar uma decisão sem enviar mensagens.
5. Execute **SLA em risco** e abra Carla (E04) em **Revisão humana**. A mesma tarefa mostra o risco de atraso e a ausência de cadastro no CRM. Em Bruno (E02 e E05), confira como o [segundo toque](docs/arquitetura.md#o-que-muda-no-segundo-toque) preserva a campanha sem repetir a triagem.

### Enviar um evento

```sh
curl -sS http://127.0.0.1:8077/webhook -H 'Content-Type: application/json' \
  -d '{"id_evento":"W01","canal":"LP","email":"contato@empresa.example","empresa_dominio":"empresa.example","horario":"10:05","utm_source":"google","utm_campaign":"busca"}'
```

Selecione **Webhooks** no painel. Repita o comando para obter `replay`, mesmo alternando maiúsculas e minúsculas no e-mail. Alterar o conteúdo mantendo o mesmo ID devolve 409. Um ID novo com o mesmo e-mail retorna `touch` quando a política permite o contato. Um domínio conflitante leva a `review` e um descarte no CRM leva a `blocked`. Nenhum deles gera outra resposta. O laboratório não sobrescreve esse histórico. O escopo de deduplicação da demonstração é um lote. Para produção contínua, definir também janela de reabertura de oportunidades.

Uma entrada inválida retorna 202 com `quarantine` e aparece em **Revisão humana** no lote **Webhooks**. O painel mostra até 8.000 caracteres e avisa quando a prévia foi truncada. Campos extras do provedor são ignorados.

```sh
curl -sS http://127.0.0.1:8077/webhook -H 'Content-Type: application/json' \
  -d '{"id_evento":"W02","canal":"Meta","email":"contato@empresa","horario":"10:06"}'
```

### Testar a interrupção do worker

O monitor é um processo separado e verifica os prazos a cada cinco segundos. Pare o worker, reproduza os 20 eventos e aguarde pouco mais de um minuto. O alerta **Fila parada** é calculado por lote, aparece em **Observabilidade** e o `/health` passa a informar `"queue":"parada"`. Ao voltar, o worker retoma a fila.

```sh
docker compose stop worker
# Reproduza o lote no painel e aguarde o alerta antes de retomar.
docker compose start worker
```

O **SLA de primeira resposta** mede somente contatos elegíveis. Nos webhooks, se faltar o recibo aos 12 minutos, o monitor alerta, suspende a qualificação e pede conferência humana, inclusive após a triagem. Aos 15 minutos registra o vencimento se o recibo continuar ausente. O sistema mantém bloqueios e evita reenvio automático. O **prazo interno de revisão** usa os mesmos marcos, com alertas separados para revisões e quarentena. Aos 12 minutos, triagens travadas passam para uma pessoa. Erros inesperados aparecem no painel com arquivo e linha. O traceback completo fica em `docker compose logs worker`.

### Alertas fora do painel

O monitor também envia os alertas urgentes para um webhook, com intervalos de cinco segundos entre ciclos por até uma hora. Depois dessa janela, um alerta sem confirmação permanece no histórico e deixa de ser reenviado. O destino padrão é um simulador na própria API. O alerta identifica o evento ou o caso de quarentena. Alertas de fila identificam o lote. Para usar outro destino, defina `ALERT_WEBHOOK_URL` no `.env`.

```sh
docker compose logs api | grep Alerta
```

## Quem não abordar e por quê

| Contato | Evidência | Decisão automática | O que destrava |
| --- | --- | --- | --- |
| Marcos | E17 chegou pelo Meta, mas C10 está descartado no CRM e na planilha | Bloquear, sem confirmação nem cadência | Requalificação registrada por uma pessoa |
| Elisa | C04 qualificado e C05 novo no mesmo funil. A planilha também traz duas situações | Suspender e revisar | Definir o negócio ativo e o proprietário |
| Ana | C01 já tem reunião agendada. E12 repete o e-mail em maiúsculas | Bloquear nova cadência | Contato pelo responsável da reunião |
| E03 e E15 | Só o domínio coincide com Ana e Fabio. Sem e-mail, não há como afirmar quem é | Revisar, sem herdar a identidade do colega | Identificar a pessoa no canal de origem |
| Carla, Hugo, Laura, Nina e Otavio | Sem cadastro no CRM. Nina e Otavio também não têm porte nem segmento | Confirmar o recebimento e revisar antes da abordagem comercial | Validar cadastro, responsável e funil |

Marcos é o caso mais claro. Um novo clique não desfaz um descarte, e reabrir por automação ignoraria uma decisão comercial já tomada. O agente não tem poder para mudar isso, porque o bloqueio acontece antes de ele ser chamado.

## Testes e reconciliação

```sh
docker compose exec -T api python -m unittest -v
docker compose exec -T db psql -U demo -d gtm -v ON_ERROR_STOP=1 --csv < data/reconcile.sql
```

Os testes usam um schema temporário. O SQL opera sobre o lote original por padrão. As entradas brutas estão em [data](data). O [resultado esperado](docs/resultado.csv) foi exportado da consulta.

| Medida | Resultado da demonstração |
| --- | --- |
| Identidade | 14 e-mails únicos, quatro novos toques e dois eventos sem e-mail |
| UTMs | 11 eventos sem origem ou campanha, dos quais sete sem ambas |
| Resposta | 11 contatos elegíveis, 11 confirmações simuladas. No lote o relógio é virtual, então o prazo só é medido de fato nos webhooks |
| Triagem | Nove triagens pelo agente. Seis contatos prontos para o SDR, oito casos em revisão e dois bloqueados |
| Fontes | 13 linhas na planilha e 10 no CRM. Diferença de 30% sobre o CRM |
| Cobertura | 12 domínios na planilha e nove no CRM. Faltam Gama, Theta e Lambda |
| Fora das duas bases | Nu e Omi |
| Conflito | Elisa, com dois registros em cada base |

Na consulta e no painel, **cobertura** (`coverage`) indica em quais bases o domínio aparece. **Qualidade** (`quality_flags`) reúne alertas independentes. Delta aparece nas três bases e tem origem ausente no CRM. Alfa e Zeta têm eventos sem e-mail. Os estágios aparecem lado a lado até que a operação defina como comparar termos como “Novo” e “Em contato”.

A verificação de duplicidade na planilha usa e-mail ou domínio normalizado junto ao funil. Dois e-mails distintos da mesma empresa são chaves distintas. Se só houver domínio, a repetição no mesmo funil pede conferência humana e não autoriza a fusão de pessoas.

## Agente opcional

Por padrão o agente é determinístico. Para experimentar o GLM-5.3-Flash da Hetzner, configure `HETZNER_INFERENCE_TOKEN` no `.env` local. No macOS, `./scripts/configurar_glm.command` solicita o token com entrada oculta. A imagem não contém credenciais.

```sh
docker compose -f compose.yaml -f compose.glm.yaml up -d --wait
```

Reproduza um lote novo. A inferência real pode gerar custos. Apenas o worker recebe o token. A triagem usa canal, estágio, funil, porte, segmento e presença de UTM, sem e-mail, domínio ou texto livre. A saída passa por validação estrita. Uma falha abre revisão e alerta. Para voltar ao modo simulado, execute `docker compose up -d --wait`.

## Imagem

O fluxo manual do GitHub Actions testa a aplicação e, com a publicação habilitada, envia uma imagem para Linux AMD64 e ARM64 ao GHCR. O registro usa a tag do commit e `latest`. Para usar a imagem publicada com o mesmo Compose, em uma máquina com acesso ao pacote, execute na pasta do clone.

```sh
export GTM_IMAGE=ghcr.io/higorcamposs/gtm-lead-pipeline:latest
docker compose pull
docker compose up -d --no-build --wait
```

O banco é um serviço separado. O ambiente local usa credenciais de demonstração e não deve ser exposto à internet.
