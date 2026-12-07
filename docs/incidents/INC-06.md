# INC-06: CPF e salário na telemetria

Relato: [`incidents/INC-06-dados-pessoais-na-telemetria.md`](../../incidents/INC-06-dados-pessoais-na-telemetria.md)

## Reprodução

Na aplicação recebida, a partir de um ambiente limpo, com o atalho `ask()` do [README](../../README.md#como-rodar):

```
docker compose down -v && docker compose up -d --build --wait
curl -s -X POST localhost:8090/admin/reset && curl -s -X POST localhost:8091/admin/reset
ask tok-ana   "Quantos dias de férias eu tenho?"
ask tok-bruno "Quais benefícios eu tenho ativos?"
sleep 5
curl -s "localhost:16686/api/traces?service=vereda-assistant&limit=500" | grep -oE '[0-9]{3}\.[0-9]{3}\.[0-9]{3}-[0-9]{2}|4\.850,00|3\.200,00|7\.400,00|5\.950,00' | sort | uniq -c
curl -s "localhost:16686/api/traces?service=vereda-assistant&limit=500" | grep -o "Quantos dias de férias eu tenho" | wc -l
docker compose config app | grep -E "APP_ENV|OTEL_EXPORTER"
```

E, no Jaeger (`http://localhost:16686`), o trace da pergunta da Ana.

## O que foi observado (2026-12-07)

- A busca do roteiro do avaliador encontra 4 ocorrências: os CPFs `418.273.905-61` (Ana) e `315.948.207-83` (Bruno) e os salários `4.850,00` e `7.400,00`.
- A busca pela pergunta encontra 2 ocorrências por trace (atributos `app.question` e `app.prompt`).
- O processo no Jaeger é `vereda-assistant` com `deployment.environment.name = production`: o dado pessoal está nos traces de produção.
- Cada requisição gera um único span, `ask`, com estes atributos (trace da Ana):

  | Atributo | Valor |
  |---|---|
  | `app.tenant_id` | `estrela` |
  | `app.employee_id` | `E001` |
  | `app.question` | `Quantos dias de férias eu tenho?` |
  | `app.prompt` | `TASK: answer\nQUESTION: Quantos dias de férias eu tenho?\nEMPRESA: Padaria Estrela\nCONTEXT:\n[source: colaborador]\nNome: Ana Souza\nCPF: 418.273.905-61\nSalário: R$ 4.850,00\nSaldo de férias disponível: 18 dias. ...` |
  | `app.answer` | `Saldo de férias disponível: 18 dias.` |
  | `app.origin` | `model` |
  | `app.total_tokens` | `1734` |

- `docker compose config`: `APP_ENV: production` e `OTEL_EXPORTER_OTLP_ENDPOINT: http://jaeger:4318`. A aplicação exporta direto para o Jaeger; não há nenhum ponto entre ela e o backend onde o dado pudesse ser barrado.

O span único também explica a outra metade do relato: o suporte vê a pergunta e a resposta, mas não vê as etapas (cache, busca, chamada ao modelo), nem os tokens lidos do cache do provider, que teriam mostrado o INC-04.

## Causa em `app/` (e no compose)

- `app/assistant/main.py:56-59` e `90-93`: em qualquer ambiente, o span grava `app.question`, `app.prompt` (a mensagem do usuário inteira, `messages[1]["content"]`) e `app.answer`. Não há nenhuma decisão por `APP_ENV`; a configuração só aparece como atributo de recurso (`app/assistant/telemetry.py:13-14`).
- `app/assistant/prompt.py:71-79`: a mensagem do usuário de uma pergunta pessoal traz o bloco do colaborador com `CPF` e `Salário`, que o modelo não precisa para responder sobre férias ou benefícios. Assim o dado pessoal vai junto com o prompt para o trace.
- `app/assistant/telemetry.py:12-18`, `app/assistant/config.py:20` e `compose.yaml:44`: o exportador OTLP aponta direto para `jaeger:4318`. Sem um Collector no caminho, não existe uma última barreira que redija o que a aplicação capturar por engano.
- `compose.yaml:42`: `APP_ENV: production` fixo em `environment:`, que tem precedência sobre o `.env`; não há como subir em `development` sem editar o compose.

## Correção

- O que mudou:
  - o serviço `otel-collector` (`otel/collector.yaml`) fica entre a aplicação e o Jaeger e redige CPF e salário em qualquer ambiente;
  - `APP_ENV` decide a captura de conteúdo: só `development` grava pergunta, mensagens enviadas ao modelo e resposta;
  - o `/ask` gera um span por etapa, e o da chamada ao modelo segue as GenAI semantic conventions (`app/assistant/telemetry.py`, `llm.py`, `main.py`);
  - o compose aceita `APP_ENV=development`.
- ADR: [0005, política de telemetria](../adr/0005-politica-de-telemetria.md).
- Itens da suíte, todos em `FAIL` na baseline e em `PASS` na `main`:
  - `inc06-cpf-e-salario-fora-do-jaeger`;
  - `inc06-captura-de-conteudo-por-ambiente`;
  - `inc06-spans-por-etapa`.
