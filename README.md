# Fluxo GTM

Pipeline de leads B2B com webhook, triagem, reconciliação por conta e laboratório de falhas. Os 20 eventos, o CRM e a planilha são fictícios. O painel funciona sem credencial e sem enviar mensagens reais.

**[Arquitetura e deduplicação](docs/arquitetura.md) · [Webhook](app/api.py) · [Worker](app/worker.py) · [SQL](data/reconcile.sql) · [Resultado esperado](docs/resultado.csv) · [Nota executiva](docs/nota-executiva.md)**

![Painel da demonstração](docs/painel.png)

## Executar

Requer Docker com Compose v2. A aplicação abre somente na interface local.

```sh
git clone https://github.com/higorcamposs/gtm-lead-pipeline.git
cd gtm-lead-pipeline
docker compose up -d --build --wait
```

Abra [o painel](http://127.0.0.1:8077) ou [a documentação da API](http://127.0.0.1:8077/docs). Aguarde a fila terminar. Use `PORT=8090 docker compose up -d --build --wait` se a porta estiver ocupada. Para interromper, rode `docker compose down`. O histórico fica no volume do projeto.

### Conferir em três minutos

1. Em **Pipeline**, abra João e confira E14 e E19. Ele entrou pelo Meta e voltou pelo Google. A atribuição preserva os dois toques e existe apenas um recibo.
2. Filtre por E17. O descarte no CRM bloqueia uma nova cadência. Em **Reconciliação**, compare C04 e C05 com as linhas 5 e 6 da planilha.
3. Em **Laboratório**, execute o erro 429 persistente. Acompanhe em **Observabilidade** o retorno à fila e o uso da segunda fonte. Cada cenário usa um lote próprio.
4. Simule uma resposta inválida do agente. Confira em **Revisão humana** o motivo, o recibo anterior à triagem e a opção de registrar uma decisão sem enviar mensagens.

### Enviar um evento

```sh
curl -sS http://127.0.0.1:8077/webhook -H 'Content-Type: application/json' \
  -d '{"id_evento":"W01","canal":"LP","email":"contato@empresa.example","empresa_dominio":"empresa.example","horario":"10:05","utm_source":"google","utm_campaign":"busca"}'
```

Selecione **Webhooks** no painel. Repita o comando para obter `replay`. Alterar o conteúdo mantendo o mesmo ID devolve 409. Um ID novo com o mesmo e-mail registra `touch`. O laboratório não sobrescreve esse histórico. O escopo de deduplicação da demonstração é um lote. Para produção contínua, definir também janela de reabertura de oportunidades.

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
| Resposta | 11 contatos elegíveis, 11 confirmações simuladas dentro de 15 minutos |
| Fontes | 13 linhas na planilha e 10 no CRM. Diferença de 30% sobre o CRM |
| Cobertura | 12 domínios na planilha e nove no CRM. Faltam Gama, Theta e Lambda |
| Fora das duas bases | Nu e Omi |
| Conflito | Elisa, com dois registros em cada base |

## Agente opcional

Por padrão o agente é determinístico. Para experimentar o GLM-5.3-Flash da Hetzner, configure `HETZNER_INFERENCE_TOKEN` no `.env` local. No macOS, `./scripts/configurar_glm.command` solicita o token com entrada oculta. A imagem não contém credenciais.

```sh
docker compose -f compose.yaml -f compose.glm.yaml up -d --wait
```

Reproduza um lote novo. A inferência real pode gerar custos. Apenas o worker recebe o token. A triagem usa canal, estágio, funil e indicadores de cobertura, sem e-mail, domínio ou texto livre. A saída passa por validação estrita. Uma falha abre revisão e alerta. Para voltar ao modo simulado, execute `docker compose up -d --wait`.

## Imagem

O fluxo manual do GitHub Actions testa a aplicação e, com a publicação habilitada, envia uma imagem para Linux AMD64 e ARM64 ao GHCR. O registro usa a tag do commit e `latest`. Para usar a imagem publicada com o mesmo Compose, em uma máquina com acesso ao pacote, execute na pasta do clone.

```sh
export GTM_IMAGE=ghcr.io/higorcamposs/gtm-lead-pipeline:latest
docker compose pull
docker compose up -d --no-build --wait
```

O banco é um serviço separado. O ambiente local usa credenciais de demonstração e não deve ser exposto à internet.
