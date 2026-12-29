# Pipeline de leads B2B

```mermaid
flowchart TD
  A[LP · Meta · WhatsApp · App] --> B[Webhook]
  B -->|Inválido| H[Quarentena ou revisão humana]
  B -->|Válido| C[(PostgreSQL · eventos e identidade)]
  C --> D{Política de contato}
  F[HubSpot · dois funis] --> D
  D -->|Identidade incerta ou conflito| H
  D -->|Descartado ou reunião agendada| X[Bloquear nova abordagem]
  D -->|Novo toque sem restrição| V[Preservar histórico e decisão]
  D -->|Primeira entrada elegível| R[Confirmação simulada única]
  R --> Q[Fila · cadastro A com retry e complemento B]
  Q -->|Perfil incompleto| H
  Q -->|Perfil completo| L[Agente e validação por código]
  L -->|Falha ou dúvida| H
  L -->|Qualificar| T[Análise comercial]
  C -.-> M[Monitor de prazos e alertas]
  M -->|Triagem travada ou recibo ausente| H
  C --> P[Reconciliação SQL e painel]
  F --> P
  S[Planilha da operação] --> P
```

## Fontes e identidade

O PostgreSQL centraliza o histórico de eventos, contatos, recibos, decisões e tarefas. O CRM define estágio e funil. A planilha ajuda a detectar divergências e pode suspender uma abordagem. As duas fontes comerciais são fotografias estáticas.

- **Evento.** A chave é lote e ID. Repetição idêntica após normalização retorna `replay`. O mesmo ID com conteúdo divergente retorna 409. Um novo ID para a mesma pessoa preserva mais um toque, sem novo recibo.
- **Pessoa.** A chave de contato é o e-mail sem espaços externos e em minúsculas, comum aos dois funis. E01 e E12 são Ana. E03 e E15 ficam separados porque domínio identifica a conta, sem comprovar identidade pessoal.
- **Negócio.** Preservar os IDs do CRM. Se um e-mail aparecer em Key Accounts e Pipe Imobiliária, suspender a abordagem até validar negócio ativo e proprietário. Dois colegas no mesmo domínio podem estar em funis diferentes. Um descarte tem prioridade de bloqueio. No caso de Elisa, os dois negócios estão no mesmo funil e há divergência de estágio.
- **Atribuição.** O painel ordena os toques por horário e ID. Em E14 e E19, Facebook é a primeira origem e Google a última. A campanha de E05 não preenche retroativamente a lacuna de E02. Para vários dias, o evento precisaria incluir data e fuso.

## O que muda no segundo toque

A triagem usa o primeiro evento aceito para aquele contato no lote (`first_event`). O histórico de atribuição segue o horário dos eventos. Se uma entrega chegar fora de ordem, esses dois critérios podem apontar para eventos diferentes.

Bruno entrou pelo Meta em E02 sem campanha. Em E05, a landing page registrou `meta_b2b`. Mesmo que os dois eventos já estejam disponíveis quando o worker começar, o agente recebe `canal=Meta` e `utm_completa=false`. E05 fica no histórico sem alterar a decisão, reiniciar o SLA, gerar outro recibo ou chamar o agente outra vez.

A cada novo ID, o sistema consulta novamente as restrições comerciais. Se o segundo toque de Bruno declarasse outra empresa, a conta passaria para revisão. Um descarte no CRM ou uma reunião já marcada bloquearia a abordagem. O bloqueio tem prioridade e um toque posterior sem conflito não libera o contato.

A mudança invalida a reserva do worker e retira a recomendação da tela. A trilha preserva decisões anteriores. A elegibilidade, o recibo e o prazo da primeira resposta permanecem ligados à entrada original.

Essa regra evita abordar duas vezes quem só mudou de canal. Uma limitação é que um novo pedido explícito de reunião também não dispara requalificação automática. Em produção, eu encaminharia esse sinal ao responsável para validar a intenção, o negócio ativo e eventuais bloqueios antes de uma nova abordagem.

## Dois controles de prazo

| Controle | Quem entra | O que encerra o prazo |
| --- | --- | --- |
| SLA de primeira resposta | Contatos elegíveis | Recibo da confirmação simulada, até 15 minutos após a entrada |
| Prazo interno de revisão | Pendências humanas e quarentena | Registro da conclusão pelo responsável |

Nos webhooks, ambos usam a entrada como referência. Adotei 15 minutos também como limite interno da demonstração. Aos 12 minutos, uma triagem travada ou a falta do recibo exige revisão humana. Se a triagem já terminou, a falta do recibo também suspende a qualificação. O monitor mantém eventuais bloqueios comerciais. A equipe deve conferir o canal antes de qualquer reenvio, pois a mensagem pode ter chegado. Aos 15, sinaliza separadamente cada pendência que continua aberta. Uma revisão vencida não altera o SLA de uma resposta pontual.

O recibo é gravado na transação de entrada, antes de consultar a IA. O laboratório usa tempo virtual de dois segundos ou 12 minutos no cenário de contingência. O webhook usa o relógio do servidor. O monitor observa filas paradas por lote em ambos os modos e aplica os prazos reais somente a webhooks.

Cada contato tem uma tarefa de revisão por lote. Motivos distintos ficam na mesma tarefa, na ordem em que surgiram. A repetição de uma varredura ou de um ID não reabre uma tarefa concluída. Um motivo novo ou outro evento conflitante pode reabri-la. A conclusão anterior permanece na trilha. Ao atualizar um banco existente, o sistema recupera os motivos da trilha de execução e mantém as conclusões já registradas.

## Falhas e limites

- **Entrada inválida.** A API registra uma prévia de até 8.000 caracteres do conteúdo serializado e retorna 202. O resumo SHA-256 considera o conteúdo completo para reconhecer reenvios. Campos extras em eventos válidos são ignorados.
- **Fila.** O worker reserva a tarefa por 30 segundos com `FOR UPDATE SKIP LOCKED`. A transação termina antes de chamar o modelo. A versão da reserva impede que um resultado antigo substitua uma decisão posterior. Uma retomada pode repetir a inferência.
- **Enriquecimento.** E06 e E11 simulam HTTP 429. O atraso respeita `Retry-After`, espera exponencial e variação aleatória. Após três tentativas ou retorno incompleto, B preenche as lacunas de A. Sem porte ou segmento, o caso segue direto para uma pessoa. Os dados de [enriquecimento](../data/enriquecimento.csv) são fictícios.
- **Agente.** Só pode sugerir qualificação ou revisão. O código valida a saída e exige revisão se faltar cadastro no CRM ou se o modelo falhar. Erros inesperados do worker geram registro de arquivo e linha e revisão após três falhas.
- **Alertas.** O monitor roda em processo separado. Agrupa até 50 alertas urgentes e tenta enviá-los por até uma hora. Uma falha prolongada pode impedir a entrega. O destino deve deduplicar por ID caso o envio ocorra e a confirmação falhe.

Em produção, seria necessário autenticar webhooks, validar permissões e canais de contato, definir retenção dos dados e monitorar o próprio monitor. O canal simulado precisaria de uma fila de envio com chave idempotente e confirmação do provedor. O recibo local comprova a decisão da automação, sem demonstrar entrega externa ou atendimento humano.
