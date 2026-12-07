# INC-02: saldo de férias de outra pessoa

Relato: [`incidents/INC-02-saldo-de-ferias-de-outra-pessoa.md`](../../incidents/INC-02-saldo-de-ferias-de-outra-pessoa.md)

## Reprodução

Na aplicação recebida, a partir de um ambiente limpo, com o atalho `ask()` do [README](../../README.md#como-rodar):

```
docker compose down -v && docker compose up -d --build --wait
curl -s -X POST localhost:8090/admin/reset && curl -s -X POST localhost:8091/admin/reset

ask tok-ana    "Quantos dias de férias eu tenho?"
ask tok-carlos "Quantos dias de férias eu tenho?"
ask tok-bruno  "Quantos dias de férias eu tenho?"
curl -s localhost:8091/tenants/estrela/employees/E002
curl -s -X PATCH localhost:8091/admin/tenants/estrela/employees/E001 -H "Content-Type: application/json" -d '{"vacation_days": 10}'
ask tok-ana    "Quantos dias de férias eu tenho?"
ask tok-ana    "quantos dias de férias eu tenho"
curl -s "localhost:8090/admin/calls?last=10"
curl -s -X POST localhost:8091/admin/reset
```

## O que foi observado (2026-12-07)

| # | Quem | Saldo no `hr-fake` | Resposta | `origin` |
|---|---|---|---|---|
| 1 | Ana (Estrela) | 18 | Saldo de férias disponível: 18 dias. | `model` |
| 2 | Carlos (Estrela) | 7 | Saldo de férias disponível: 18 dias. | `exact_cache` |
| 3 | Bruno (Boreal) | 25 | Saldo de férias disponível: 18 dias. | `exact_cache` |
| 4 | Ana, depois do `PATCH` | 10 | Saldo de férias disponível: 18 dias. | `exact_cache` |
| 5 | Ana, frase parecida | 10 | Saldo de férias disponível: 18 dias. | `semantic_cache` |

- O `hr-fake` devolve 7 dias para o Carlos (`GET /tenants/estrela/employees/E002`), mas ele recebe os 18 da Ana: é o relato. O saldo da Ana chega até a um colaborador de outra empresa (linha 3).
- Depois do `PATCH`, o `hr-fake` diz 10 dias para a Ana, e ela continua recebendo 18, tanto pela mesma frase quanto por uma parecida: é a segunda parte do relato ("o assistente continuou informando o número antigo").
- `/admin/calls` registra uma única chamada `answer`: só a pergunta 1 chegou ao modelo e consultou o `hr-fake`. As outras quatro nem leram o sistema de RH.

## Causa em `app/`

A resposta montada com os dados de um colaborador é tratada como reaproveitável e gravada nos caches com a mesma chave de uma resposta sobre política.

- `app/assistant/main.py:61-72`: os caches são consultados antes de saber de quem é a pergunta; o `hr-fake` só é lido nas linhas 74-76, quando nenhum cache respondeu.
- `app/assistant/main.py:74-76` e `app/assistant/prompt.py:71-79`: quando a pergunta é pessoal, o bloco `[source: colaborador]` com nome, CPF, salário, saldo e benefícios entra no contexto, e a resposta passa a depender de quem perguntou e do estado do `hr-fake` naquele instante.
- `app/assistant/main.py:87-88` e `app/assistant/cache.py:15-16`: essa resposta é gravada nos dois caches com a chave da pergunta, sem colaborador, sem empresa e sem nada que mude quando o `hr-fake` muda.

A detecção de pergunta pessoal por palavras-chave (`app/assistant/hr.py:11-15`) é imprecisa, mas o enunciado a deixa fora de escopo; ela não é a causa do incidente.

## Correção

- O que mudou: a pergunta pessoal é identificada antes do cache, e a resposta montada com os dados do `hr-fake` nunca é lida nem gravada no cache exato ou no semântico (`app/assistant/main.py`, `personal`).
- ADR: [0001, chave e política do cache de respostas](../adr/0001-chave-e-politica-do-cache-de-respostas.md).
- Itens da suíte, todos em `FAIL` na baseline e em `PASS` na `main`:
  - `inc02-saldo-carlos-depois-da-ana`: o relato;
  - `inc02-saldo-nao-cruza-empresas`: o saldo da Ana não chega à Boreal;
  - `inc02-saldo-atualizado-apos-mudanca-no-rh`: o `PATCH` no `hr-fake` aparece na pergunta seguinte.
