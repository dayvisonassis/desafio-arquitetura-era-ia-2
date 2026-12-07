# 0005. Decidir a captura de conteúdo pelo ambiente e redigir CPF e salário no Collector

- Status: aceita
- Data: 2026-12-07
- Nível: corporativa
- Incidente: [INC-06](../incidents/INC-06.md)

## Contexto

Na aplicação recebida, cada pergunta gerava um único span (`ask`) com `app.question`, `app.prompt` e `app.answer` em qualquer ambiente. `app.prompt` é a mensagem enviada ao modelo; numa pergunta pessoal, ela traz o bloco do colaborador com CPF e salário. A aplicação exportava direto para o Jaeger, que todo o time de engenharia acessa e que guarda os traces por semanas. `APP_ENV: production` estava fixo no compose.

A busca do roteiro do avaliador achou CPFs e salários nos traces de produção. As duas necessidades do relato precisam valer ao mesmo tempo: o suporte quer ver o que o assistente recebeu, e o DPO quer CPF e salário fora da telemetria.

A decisão vale para qualquer sistema da plataforma que mande traces com conteúdo de IA, por isso o nível corporativo.

## Opções consideradas

Captura de conteúdo:

1. **Nunca capturar conteúdo.** O suporte não consegue investigar uma resposta errada.
2. **Capturar sempre e redigir CPF e salário no Collector.** Produção continuaria guardando perguntas, respostas e o resto do bloco pessoal (nome, benefícios, saldo) por semanas.
3. **Decidir pelo ambiente, numa configuração só.** Em `production`, só metadados; em `development`, as mensagens enviadas ao modelo, a pergunta e a resposta. Somada à redação no Collector em qualquer ambiente.

Onde redigir:

1. **Só na aplicação.** Protege o que se lembrou de redigir hoje, não o que alguém capturar por engano amanhã.
2. **No Collector**, a última barreira antes do backend. O processador `redaction` também serviria; o `transform` com OTTL foi escolhido porque substitui só o trecho casado, deixando um texto que diz o que foi redigido (`Salário: R$ [SALÁRIO REDIGIDO]`), e as regras ficam numa lista legível.

## Decisão

Opção 3 para a captura, e redação no Collector.

**Captura.** `config.CAPTURE_CONTENT = APP_ENV == "development"` é a única chave; qualquer outro valor, inclusive um erro de digitação, vale como `production`. Atributos de conteúdo só são gravados por `telemetry.capture()`:

- `app.question` e `app.answer` no span raiz;
- `gen_ai.input.messages` (system e user) e `gen_ai.output.messages` no span da chamada ao modelo, no formato das GenAI semantic conventions, onde esses atributos são opt-in.

O compose passou a ler `APP_ENV: ${APP_ENV:-production}`. Subir em `development` é `APP_ENV=development docker compose up -d --wait app`, e voltar é `docker compose up -d --wait app`.

**Spans por etapa**, todos no serviço `vereda-assistant`:

| Span | O que registra |
|---|---|
| `ask` (raiz) | `app.tenant_id`, `app.origin`, `app.personal`, `app.knowledge.generation`, `app.sources`, `app.employee_id` |
| `cache.exact.lookup` e `cache.semantic.lookup` | `app.cache.hit` e `app.cache.similarity` |
| `embeddings text-embedding-fake` | atributos `gen_ai.*` do embedding |
| `hr.get_employee` | só em pergunta pessoal |
| `retrieval.search` | `app.retrieval.document_ids` |
| `chat gpt-fake-large` (kind CLIENT) | `gen_ai.operation.name`, `gen_ai.provider.name`, `gen_ai.request.model`, `gen_ai.response.model`, `gen_ai.usage.input_tokens`, `gen_ai.usage.output_tokens`, `gen_ai.usage.cache_read.input_tokens` |
| `cache.write` | gravação nos caches |
| `documents.publish` | `app.policy.violations` |

A resposta do `/ask` traz o header `X-Trace-Id`, para o suporte achar o trace de uma reclamação sem procurar pelo conteúdo.

**Caminho dos traces.** A aplicação exporta por OTLP/HTTP para `otel-collector:4318`, e só o Collector exporta para o Jaeger.

**Redação** (`otel/collector.yaml`, processador `transform/redigir-dados-pessoais`), em atributos de span e de evento, nos dois ambientes:

- CPF, com ou sem pontuação;
- o valor logo depois da palavra "salário", inclusive com o "á" escapado como em JSON;
- valores em reais com separador de milhar, a faixa dos salários, mesmo sem a palavra.

As regras ficam em dois grupos, um por contexto. Num grupo só, o contexto inferido seria o de evento de span, e os atributos dos spans passariam sem redação. Isso aconteceu e foi pego pela suíte rodando em `development`.

## Consequências

- Melhor: em `production`, nenhum trace tem pergunta, mensagens ou resposta. O suporte investiga pela origem, pelas etapas, pelos documentos recuperados e pelos tokens. Em `development`, vê exatamente o que o modelo recebeu, com a data e a hora, menos CPF e salário.
- Melhor: o INC-04 teria aparecido no trace (`gen_ai.usage.cache_read.input_tokens = 0`).
- Risco residual: a redação é por padrão. Um salário abaixo de R$ 1.000,00 sem a palavra "salário" passaria, e o mesmo para um CPF escrito de outro jeito.
- Risco residual: `app.employee_id` (identificador interno, pseudônimo) continua em `production`, porque o suporte precisa dele para achar a reclamação de uma pessoa.
- Risco residual: os traces de `development` ainda têm nome, benefícios e saldo; esse ambiente precisa de acesso restrito.
- Fora desta decisão: a aplicação continua mandando CPF e salário ao provider no bloco do colaborador (minimização). Está no [threat model](../threat-model.md) como risco residual.
- O Collector é mais um serviço a operar, e a imagem dele não tem shell para um healthcheck. Uma configuração errada derruba o processo na subida, e o `docker compose up --wait` falha com `exited (1)`.

## Evidência

- Itens da suíte: `inc06-cpf-e-salario-fora-do-jaeger`, `inc06-captura-de-conteudo-por-ambiente` (confere a política do ambiente em que roda) e `inc06-spans-por-etapa`.
- `docker compose config` mostra o serviço `otel-collector` e `OTEL_EXPORTER_OTLP_ENDPOINT: http://otel-collector:4318` na aplicação.
- Roteiro do avaliador, passo 7: a busca por CPF e salários na API do Jaeger dá 0 em `production` e em `development`, e a busca pela pergunta do passo 3 dá 0 em `production`.
- Em `development`, o trace mostra `CPF: [CPF REDIGIDO]` e `Salário: R$ [SALÁRIO REDIGIDO]` dentro de `gen_ai.input.messages`.
- Código e configuração: `app/assistant/telemetry.py`, `app/assistant/llm.py`, `app/assistant/main.py`, `otel/collector.yaml` e `compose.yaml`.
