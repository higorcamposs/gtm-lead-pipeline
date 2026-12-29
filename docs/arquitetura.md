# Identidade, resposta e reconciliação

```mermaid
flowchart TD
  A[LP · Meta · WhatsApp · App] --> B[Webhook validado]
  B --> C[(PostgreSQL · evento único por lote e ID)]
  C --> D{Pessoa identificada?}
  D -->|Sem e-mail| H[Revisão humana]
  D -->|E-mail normalizado| E{Política de contato}
  F[HubSpot · dois funis] --> E
  S[Planilha · evidência auxiliar] --> E
  E -->|Conflito| H
  E -->|Descartado ou reunião agendada| X[Bloquear cadência]
  E -->|Elegível| R[Uma confirmação simulada por contato]
  R --> Q[Fila persistente · enriquecimento com retry]
  Q --> L[Agente · validar JSON em código]
  L -->|Falha ou cadastro ausente| H
  L -->|Qualificar| T[Análise comercial por SDR]
  C --> P[SQL por domínio e dashboard]
  F --> P
  S --> P
  H --> P
```

## Quem decide cada campo

PostgreSQL consolida eventos, identidade, recibos, tarefas e trilha de decisões. O CRM é a referência de estágio e funil. A planilha sinaliza divergências. As duas entradas comerciais são fotografias estáticas. Nenhuma integração grava em serviços externos.

- **Evento** — chave única por lote e ID. Repetir o mesmo conteúdo devolve `replay`. O mesmo ID com conteúdo diferente devolve HTTP 409. Outro evento para a mesma pessoa entra como toque e preserva as UTMs originais.
- **Pessoa** — usar o e-mail sem espaços externos e em minúsculas nos dois funis. E01 e E12 são Ana. E03 e E15 têm apenas domínio e seguem separados. Domínio serve para comparar contas. E14 e E19 mantêm Facebook como primeira origem e Google como última. E05 não reescreve a campanha ausente de E02.
- **Negócio** — preservar cada ID do HubSpot. Se houver dois negócios, mesmo entre Key Accounts e Pipe Imobiliária, suspender a abordagem e pedir confirmação de proprietário, intenção e negócio ativo. A mesma pessoa pode ter negócios legítimos distintos. Em Elisa, C04 e C05 conflitam e a planilha tampouco resolve o estágio. Em Marcos, C10 descartado prevalece sobre a nova captura E17.
- **Atribuição** — painel ordena os toques por horário do dia e ID. Em produção, usar data, fuso e ID imutável do provedor. Uma UTM incompleta permanece desconhecida. Origem do canal e origem de mídia são conceitos separados.

## O que conta como resposta

No laboratório, cada entrada identificada e elegível representa uma solicitação que admite uma confirmação transacional. Não se presume permissão para prospecção. A origem LP, Meta, App ou WhatsApp sozinha não demonstraria essa permissão em produção.

O recibo simulado é gravado na mesma transação da entrada antes de qualquer dependência de IA. No lote, o relógio virtual parte do horário do evento e avança dois segundos ou 12 minutos na contingência. No webhook, mede-se da recepção no servidor até o registro do recibo. O alerta de risco ocorre aos 12 minutos no cenário de contingência. Todos os alertas ficam na trilha do painel. Encaminhamento humano não conta como resposta.

Dos 14 contatos identificados, dois ficam bloqueados e um tem conflito. Assim, há 11 confirmações elegíveis. Os dois eventos sem e-mail também ficam fora desse denominador. Com o agente simulado, seis contatos seguem para qualificação e oito casos ficam em revisão, incluindo cinco já confirmados sem vínculo no CRM.

## Falhas e limites

O worker reserva tarefas por 30 segundos com `FOR UPDATE SKIP LOCKED`. Não mantém uma transação aberta durante a chamada de IA. A versão da reserva impede uma resposta antiga de substituir o resultado atual. Uma interrupção pode repetir a inferência, mas o recibo continua único.

O enriquecimento mockado simula HTTP 429 em E06 e E11. A espera respeita o maior valor entre `Retry-After` e o atraso exponencial, mais uma variação aleatória. Após três tentativas ou numa ausência de cadastro, a segunda fonte verifica cobertura na planilha. O modelo só sugere qualificação ou revisão. O código valida a saída e envia erros, timeouts e falta de cadastro para pessoas.

Antes de operar com clientes reais, seria preciso autenticar webhooks, validar permissões e canais, segregar organizações, definir retenção e substituir o recibo local por uma fila transacional com chave idempotente, confirmação do provedor e monitor independente de prazos. A simulação não comprova entrega externa nem atendimento humano em 15 minutos.
