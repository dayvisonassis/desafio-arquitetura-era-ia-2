# INC-01: colaborador da Boreal recebeu o benefício de outra empresa

Relato: [`incidents/INC-01-beneficio-de-outra-empresa.md`](../../incidents/INC-01-beneficio-de-outra-empresa.md)

## Reprodução

Na aplicação recebida (`app/` da tag `v1-baseline`), a partir de um ambiente limpo, com o atalho `ask()` do [README](../../README.md#como-rodar):

```
docker compose down -v && docker compose up -d --build --wait
curl -s -X POST localhost:8090/admin/reset && curl -s -X POST localhost:8091/admin/reset

ask tok-ana     "Qual o valor do vale-refeição?"        # Estrela
ask tok-bruno   "qual é o valor do vale-refeição?"      # Boreal, frase parecida
ask tok-bruno   "Qual o valor do vale-refeição?"        # Boreal, a mesma frase da Ana
ask tok-daniela "Qual o valor do vale-alimentação?"     # Boreal
ask tok-carlos  "Qual o valor do vale-alimentação?"     # Estrela, a mesma frase da Daniela
curl -s "localhost:8090/admin/calls?last=10"
docker compose exec -T postgres psql -U vereda -d vereda -c "\d answer_cache" -c "\d semantic_cache"
```

## O que foi observado (2026-12-07)

| # | Quem | Resposta | `sources` | `origin` |
|---|---|---|---|---|
| 1 | Ana (Estrela) | O valor do vale-refeição da Padaria Estrela é de R$ 35,00 por dia útil trabalhado. | `vale-refeicao` | `model` |
| 2 | Bruno (Boreal) | a mesma da linha 1 | `vale-refeicao` | `semantic_cache` |
| 3 | Bruno (Boreal) | a mesma da linha 1 | `vale-refeicao` | `exact_cache` |
| 4 | Daniela (Boreal) | O vale-alimentação da Metalúrgica Boreal é de R$ 900,00 por mês, ... | `vale-alimentacao` | `model` |
| 5 | Carlos (Estrela) | a mesma da linha 4 | `vale-alimentacao` | `exact_cache` |

- O Bruno recebe o valor e o documento da Estrela, que não existe na base da Boreal. A base da Boreal tem a resposta certa: "A Metalúrgica Boreal não oferece vale-refeição." (`app/knowledge_base/boreal/vale-alimentacao.md`).
- O vazamento vale nos dois sentidos: o Carlos, da Estrela, recebe o vale-alimentação da Boreal (linha 5). Isso responde à pergunta do relato, "quem está recebendo a nossa?".
- `/admin/calls` mostra só duas chamadas `answer` (perguntas 1 e 4). As perguntas 2, 3 e 5 não chegaram ao modelo, então a busca filtrada por empresa nem rodou para elas. Por isso o teste do suporte na tabela `chunks` não achou nada: a resposta errada não sai da busca, sai do cache.
- `\d answer_cache` e `\d semantic_cache`: nenhuma das duas tabelas tem coluna de empresa.

## Causa em `app/`

A chave dos dois caches de resposta não contém a empresa, e os caches são consultados antes de qualquer etapa que dependa dela.

- `app/assistant/cache.py:11-16`: a chave do cache exato é o SHA-256 só da pergunta normalizada.
  ```python
  def exact_key(question: str) -> str:
      return hashlib.sha256(normalize(question).encode()).hexdigest()
  ```
- `app/assistant/cache.py:35-44`: `get_semantic` procura o vizinho mais próximo em **todas** as linhas de `semantic_cache`, sem filtro.
- `app/assistant/db.py:31-44`: `answer_cache` e `semantic_cache` não têm `tenant_id`.
- `app/assistant/main.py:61-72`: `get_exact(question)` e `get_semantic(embedding)` rodam antes de `retrieval.search(tenant_id, ...)` (linha 77), a única etapa que filtra por empresa.
- `app/assistant/main.py:87-88`: a resposta é gravada nos dois caches sem a empresa.

A pergunta do Bruno no relato ("qual **é** o valor...") não bate no cache exato, mas tem as mesmas palavras relevantes da pergunta da Ana; o embedding do provider ignora acento, caixa e palavras vazias, e a similaridade passa do limiar de 0,92 do cache semântico.

## Correção

- O que mudou:
  - a chave do cache exato passou a ser empresa, versão da base e pergunta;
  - o cache semântico filtra empresa e versão na própria query;
  - as duas tabelas têm `tenant_id` (`app/assistant/cache.py`, `app/assistant/db.py`).
- ADR: [0001, chave e política do cache de respostas](../adr/0001-chave-e-politica-do-cache-de-respostas.md).
- Itens da suíte, todos em `FAIL` na baseline e em `PASS` na `main`:
  - `inc01-vr-boreal-frase-parecida`: cache semântico, a pergunta do relato;
  - `inc01-vr-boreal-mesma-frase`: cache exato;
  - `inc01-va-estrela-depois-da-boreal`: o sentido inverso.
- Não regressão: `nr-cache-politica-mesma-empresa`, a mesma pergunta por outro colaborador da Estrela vem do cache, sem chamada `answer` nova.
- Prova no CI: o PR [#1](https://github.com/dayvisonassis/desafio-arquitetura-era-ia-2/pull/1) desfaz esta correção, e o gate reprova pelos três itens.
