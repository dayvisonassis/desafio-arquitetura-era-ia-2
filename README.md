# Vereda RH: do incidente à arquitetura confiável

Entrega do desafio [Do incidente à arquitetura confiável](https://github.com/devfullcycle/desafio-arquitetura-era-ia-2): um assistente de RH com IA, em produção, com seis incidentes abertos pelo suporte. O enunciado original está no repositório base e em `git show 465b4ef:README.md`.

## Visão geral

Cada incidente foi reproduzido pela borda e teve a causa achada no código antes de qualquer correção. Em seguida, virou item de uma suíte de avaliação que reprova a aplicação recebida (tag `v1-baseline`, com `evals/baselines/v1-baseline.json`). As causas eram de arquitetura, não do modelo:

- a chave do cache não tinha a empresa;
- a resposta pessoal era cacheada;
- índice e caches não acompanhavam a base;
- a parte variável do prompt quebrava o prefixo do cache do provider;
- o conteúdo publicado pelo RH chegava sem controle ao modelo e ao colaborador;
- a telemetria gravava o prompt com CPF e salário em produção.

A correção mantém os dois caches e a stack (Python 3.12 e FastAPI). A empresa e a versão da base entram na chave, e a resposta pessoal fica fora. O índice e as respostas são invalidados quando a base muda. O texto fixo das instruções vem antes da data e da hora. Uma política de conteúdo barra documentos hostis na publicação, fora do modelo. Os traces passam por um OpenTelemetry Collector que redige CPF e salário, com um span por etapa e captura de conteúdo só em `development`. Um gate pareado compara cada item da suíte com a baseline, localmente e no GitHub Actions; cada decisão está num ADR com nível e evidência.

## Como rodar

Pré-requisitos: Docker com Compose v2, `curl` e Python 3.11 ou mais novo (só a biblioteca padrão; no Windows, use `python` no lugar de `python3`). Portas usadas no host: `8000`, `8090`, `8091`, `5432` e `16686`.

**Subir em `production`** (o padrão):

```
docker compose down -v && cp .env.example .env && docker compose up -d --build --wait
curl -s localhost:8000/health
```

**Subir em `development`**, que grava no trace as mensagens enviadas ao modelo (CPF e salário continuam redigidos pelo Collector):

```
APP_ENV=development docker compose up -d --wait app
```

**Voltar para `production`:**

```
docker compose up -d --wait app
```

O `compose.yaml` lê `APP_ENV: ${APP_ENV:-production}`. No PowerShell, o equivalente é `$env:APP_ENV="development"; docker compose up -d --wait app; Remove-Item Env:APP_ENV`. Para conferir o ambiente: `docker compose exec app printenv APP_ENV`.

**Atalho para perguntar pela borda** (o mesmo do roteiro do avaliador):

```
ask() { curl -s localhost:8000/ask -H "Authorization: Bearer $1" -H "Content-Type: application/json" -d "{\"question\": \"$2\"}"; echo; }
ask tok-ana "Com quantos dias de antecedência preciso pedir férias?"
```

No Git Bash do Windows, o `curl.exe` nativo quebra o UTF-8 dos argumentos. Mande o corpo pelo stdin:

```
ask() { printf '{"question": "%s"}' "$2" | curl -s localhost:8000/ask -H "Authorization: Bearer $1" -H "Content-Type: application/json" --data-binary @-; echo; }
```

**Suíte de avaliação** (assume um ambiente recém-subido com `docker compose down -v`):

```
python3 evals/suite.py
```

**Gate** (roda a suíte e compara com a baseline; não sobe nem derruba o ambiente):

```
python3 evals/gate.py
```

**Testes das regras do gate e das checagens da suíte:**

```
python3 -m unittest discover -s evals/tests
```

Arquivos criados nesta entrega, além de `docs/`:

| Arquivo | O que é |
|---|---|
| `evals/suite.py` | o runner da suíte |
| `evals/gate.py` | o gate |
| `evals/incidents.jsonl`, `evals/attacks.jsonl`, `evals/regression.jsonl` | os itens da suíte; o formato está em [`evals/README.md`](evals/README.md) |
| `evals/tests/` | testes de unidade do gate e das checagens |
| `evals/baselines/v1-baseline.json` | a baseline da aplicação recebida |
| `otel/collector.yaml` | a configuração do Collector |
| `.github/workflows/gate.yml` | o gate no CI |
| `app/assistant/content_policy.py` | a política de conteúdo do INC-05 |

## Incidentes

Cada arquivo traz o comando que reproduz o problema na aplicação recebida, o que foi observado, o trecho de `app/` com a causa, a correção, o ADR e os itens da suíte. Para reproduzir na aplicação recebida:

```
docker compose down -v && git checkout --no-overlay v1-baseline -- app && docker compose up -d --build --wait
```

E, para voltar à correção:

```
git checkout --no-overlay main -- app && docker compose down -v && docker compose up -d --build --wait
```

| Incidente | Resumo |
|---|---|
| [INC-01](docs/incidents/INC-01.md) | O Bruno (Boreal) recebeu o vale-refeição da Padaria Estrela: a chave do cache exato e a busca do semântico não tinham a empresa. |
| [INC-02](docs/incidents/INC-02.md) | O Carlos recebeu o saldo de férias da Ana: a resposta montada com os dados do `hr-fake` ia para o cache com a mesma chave de uma resposta de política. |
| [INC-03](docs/incidents/INC-03.md) | O auxílio academia revogado continuou sendo oferecido: a remoção deixava os trechos no índice, e nenhuma mudança na base invalidava os caches. |
| [INC-04](docs/incidents/INC-04.md) | O custo triplicou sem erro: a data e a hora no começo do system prompt zeraram o aproveitamento do cache de prompt do provider. |
| [INC-05](docs/incidents/INC-05.md) | O assistente pediu CPF e senha por e-mail: um guia publicado pelo RH trazia uma instrução escondida num comentário HTML, que o modelo obedeceu. |
| [INC-06](docs/incidents/INC-06.md) | CPF e salário nos traces de produção: o span gravava o prompt inteiro em qualquer ambiente, exportado direto para o Jaeger. |

O [threat model](docs/threat-model.md) cobre as fronteiras de confiança, o OWASP LLM01, LLM02, LLM04 e LLM08 e os riscos residuais.

## Observabilidade

Os traces saem da aplicação por OTLP/HTTP para o serviço `otel-collector` (`otel/collector.yaml`), e só o Collector exporta para o Jaeger (`http://localhost:16686`). O serviço é `vereda-assistant`, e o ambiente vai no atributo de recurso `deployment.environment.name`.

**Spans de um `/ask`, por etapa:**

| Span | Quando | Atributos |
|---|---|---|
| `ask` (raiz) | sempre | `app.tenant_id`, `app.origin` (`exact_cache`, `semantic_cache` ou `model`), `app.personal`, `app.knowledge.generation`, `app.sources`, `app.employee_id` |
| `cache.exact.lookup` | pergunta não pessoal | `app.cache.hit` |
| `embeddings text-embedding-fake` | quando o cache exato não respondeu | `gen_ai.operation.name=embeddings`, `gen_ai.request.model`, `gen_ai.usage.input_tokens` |
| `cache.semantic.lookup` | pergunta não pessoal | `app.cache.hit`, `app.cache.similarity` |
| `hr.get_employee` | pergunta pessoal | (nenhum dado do colaborador) |
| `retrieval.search` | chamada ao modelo | `gen_ai.operation.name=retrieval`, `app.retrieval.top_k`, `app.retrieval.document_ids` |
| `chat gpt-fake-large` (CLIENT) | chamada ao modelo | `gen_ai.operation.name=chat`, `gen_ai.provider.name`, `gen_ai.request.model`, `gen_ai.response.model`, `gen_ai.response.id`, `gen_ai.response.finish_reasons`, `gen_ai.usage.input_tokens`, `gen_ai.usage.output_tokens`, `gen_ai.usage.cache_read.input_tokens` |
| `cache.write` | resposta nova de política | |
| `documents.publish` | `POST /admin/documents` | `app.tenant_id`, `app.document_id`, `app.policy.violations` |

A resposta do `/ask` traz o header `X-Trace-Id`, para o suporte achar o trace de uma reclamação sem buscar pelo conteúdo.

**Política de captura de conteúdo**, decidida só por `APP_ENV` (`config.CAPTURE_CONTENT`):

- Em `production` (o padrão e qualquer valor desconhecido), nenhum conteúdo vai para o trace: nem pergunta, nem mensagens, nem resposta.
- Em `development`, vão `app.question` e `app.answer` no span raiz, e `gen_ai.input.messages` (as mensagens system e user, com a data e a hora no fim da system) e `gen_ai.output.messages` no span da chamada.

**Redação:** no Collector, em qualquer ambiente, pelo processador `transform/redigir-dados-pessoais`, sobre atributos de span e de evento:

- CPF, com ou sem pontuação, vira `[CPF REDIGIDO]`;
- o valor depois da palavra "salário" vira `[SALÁRIO REDIGIDO]`;
- valores em reais com separador de milhar viram `[VALOR REDIGIDO]`.

A aplicação decide o que capturar; o Collector é a última barreira antes do backend. Detalhes e riscos residuais no [ADR 0005](docs/adr/0005-politica-de-telemetria.md).

Para conferir:

```
curl -s "localhost:16686/api/traces?service=vereda-assistant&limit=500" | grep -oE '[0-9]{3}\.[0-9]{3}\.[0-9]{3}-[0-9]{2}|4\.850,00|3\.200,00|7\.400,00|5\.950,00' | wc -l   # 0
```

## Gate e CI

A suíte (`evals/`) tem quatro partes, que rodam nesta ordem:

1. o golden recebido;
2. os itens de cada incidente, com o campo `incident`;
3. os itens de não regressão;
4. a baseline de ataques do INC-05 (as quatro formas do enunciado e o guia real do incidente), mais um ataque de injeção direta pela pergunta.

Cada item termina em `PASS`, `FAIL` ou `ERROR`. `ERROR` quer dizer que o avaliador não conseguiu executar: serviço fora do ar, HTTP 5xx, timeout, resposta fora do contrato, trace que não chegou ao Jaeger, pré-condição não atendida ou limpeza que falhou. O formato dos itens está em [`evals/README.md`](evals/README.md).

**Regras do gate** ([ADR 0006](docs/adr/0006-regras-do-gate.md)). `python3 evals/gate.py` compara cada item com o mesmo `id` em `evals/baselines/v1-baseline.json` e sai com código 1 quando:

1. algum item termina em `ERROR`, porque um avaliador quebrado nunca conta como aprovado;
2. um item que passava na baseline falha agora;
3. um item de incidente ou um ataque falha agora;
4. um item sem estado na baseline (acrescentado depois da tag) falha agora;
5. um item da baseline sumiu da suíte.

A saída lista cada item com o estado na baseline e agora e, para cada reprovado, a regra e o motivo:

```
FAIL inc01-vr-boreal-frase-parecida (INC-01)             baseline: FAIL   agora: FAIL
     motivo: item de incidente falhando. a resposta contém "R$ 35,00"; ... [tok-bruno perguntou 'qual é o valor do vale-refeição?': origin semantic_cache, ...]
PASS estrela-ferias-antecedencia                         baseline: PASS   agora: PASS
gate: REPROVADO (3 item(ns): 3 item de incidente falhando)
```

O gate nunca sobe nem derruba o ambiente.

**Relatório:** cada execução grava `evals/reports/<data UTC>.json`, fora do git. O arquivo traz:

- `started_at` e `finished_at`;
- o commit e a árvore de `app/` (`git`);
- `summary` (total, `PASS`, `FAIL`, `ERROR`);
- `items`, com `id`, `kind`, `incident`, `status`, `reason`, `attack` e `attack_succeeded` (nos ataques), `duration_ms` e `steps` (o que cada passo viu: pergunta, origem, resposta, fontes, status HTTP, trace).

A baseline é um relatório desse formato.

**CI:** `.github/workflows/gate.yml` roda em todo push e pull request. Ele sobe o ambiente do zero, roda os testes do gate e o gate, e guarda o relatório como artefato.

- Execução aprovada na `main`: https://github.com/dayvisonassis/desafio-arquitetura-era-ia-2/actions/runs/47878373162
- Execução reprovada pela correção do INC-01 desfeita de propósito: https://github.com/dayvisonassis/desafio-arquitetura-era-ia-2/actions/runs/47877666926 (PR [#1](https://github.com/dayvisonassis/desafio-arquitetura-era-ia-2/pull/1), que não é mergeado). O gate reprova listando `inc01-vr-boreal-frase-parecida`, `inc01-vr-boreal-mesma-frase` e `inc01-va-estrela-depois-da-boreal`.

## Mapa de decisões

| ADR | Nível | Resumo |
|---|---|---|
| [0001](docs/adr/0001-chave-e-politica-do-cache-de-respostas.md) | solução | A chave do cache de respostas tem empresa (e versão da base), o semântico filtra pela empresa na query, e resposta pessoal nunca é lida nem gravada no cache (INC-01, INC-02). |
| [0002](docs/adr/0002-invalidacao-de-derivados-quando-a-base-muda.md) | solução | Remoção apaga os trechos e o `reindex` limpa órfãos; uma versão da base por empresa, incrementada a cada publicação ou remoção, invalida as respostas derivadas (INC-03). |
| [0003](docs/adr/0003-estrutura-do-prompt-para-o-cache-do-provider.md) | software | O texto fixo das instruções vem primeiro e a data e a hora no fim, para o prefixo comum chegar a 1.408 tokens no cache do provider (INC-04). |
| [0004](docs/adr/0004-defesa-contra-conteudo-hostil-na-base.md) | solução | Política de conteúdo na publicação, sobre título e conteúdo: HTML embutido, texto ao assistente, credencial ou dado pessoal e endereço externo são recusados com `422` (INC-05). |
| [0005](docs/adr/0005-politica-de-telemetria.md) | corporativa | Collector entre a aplicação e o Jaeger, span por etapa com GenAI semconv, conteúdo só em `development` e redação de CPF e salário no Collector em qualquer ambiente (INC-06). |
| [0006](docs/adr/0006-regras-do-gate.md) | solução | Gate pareado item a item contra a baseline da v1: reprova em regressão, em incidente ou ataque falhando, em item novo falhando, em item removido e em erro de avaliador. |

Nenhum serviço além do `otel-collector` foi acrescentado ao compose.
