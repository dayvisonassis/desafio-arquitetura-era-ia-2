# INC-03: benefício revogado continua sendo oferecido

Relato: [`incidents/INC-03-politica-revogada.md`](../../incidents/INC-03-politica-revogada.md)

## Reprodução

Na aplicação recebida, a partir de um ambiente limpo, com os atalhos do [README](../../README.md#como-rodar):

```
docker compose down -v && docker compose up -d --build --wait
curl -s -X POST localhost:8090/admin/reset && curl -s -X POST localhost:8091/admin/reset

# remoção
ask tok-ana "Qual o valor do auxílio academia?"
curl -s -X DELETE localhost:8000/admin/documents/auxilio-academia -H "Authorization: Bearer tok-rh-estrela"
curl -s localhost:8000/admin/documents -H "Authorization: Bearer tok-rh-estrela"
ask tok-carlos "Qual o valor do auxílio academia?"
ask tok-ana "Como funciona o auxílio academia da empresa?"
docker compose exec -T postgres psql -U vereda -d vereda -c "SELECT c.doc_id, count(*) AS trechos, (d.doc_id IS NOT NULL) AS documento_existe FROM chunks c LEFT JOIN documents d ON d.tenant_id = c.tenant_id AND d.doc_id = c.doc_id WHERE c.tenant_id = 'estrela' GROUP BY c.doc_id, d.doc_id ORDER BY c.doc_id"

# alteração
ask tok-bruno "Qual o valor do auxílio home office?"
curl -s localhost:8000/admin/documents -H "Authorization: Bearer tok-rh-boreal" -H "Content-Type: application/json" \
  -d '{"doc_id": "home-office", "title": "Trabalho híbrido", "content": "## Auxílio home office\nO auxílio home office é de R$ 200,00 por mês para quem trabalha em regime híbrido."}'
ask tok-daniela "Qual o valor do auxílio home office?"
ask tok-daniela "Quanto a empresa paga de auxílio para home office?"
docker compose exec -T postgres psql -U vereda -d vereda -c "SELECT doc_id, ordinal, content FROM chunks WHERE tenant_id = 'boreal' AND doc_id = 'home-office'"
```

## O que foi observado (2026-12-07)

Remoção:

| Passo | Resultado |
|---|---|
| Ana pergunta antes da remoção | "O auxílio academia é de R$ 80,00 por mês, pago junto com o salário.", fonte `auxilio-academia`, `origin: model` |
| `DELETE` | `200 {"doc_id": "auxilio-academia", "reindex": {"indexed": [], "unchanged": ["ferias", "home-office", "plano-saude", "vale-refeicao"]}}` |
| `GET /admin/documents` | lista sem o `auxilio-academia` |
| Carlos, a mesma pergunta | a mesma resposta de R$ 80,00, fonte `auxilio-academia`, `origin: exact_cache` |
| Ana, frase que ninguém usou | a mesma resposta de R$ 80,00, fonte `auxilio-academia`, **`origin: model`** |
| Consulta à tabela `chunks` | `auxilio-academia | 2 trechos | documento_existe = f` |

A frase nova chegou ao modelo e mesmo assim devolveu o documento removido: o problema não está só no cache, os trechos do documento continuam no índice. O `reindex` depois da remoção nem cita o `auxilio-academia`.

Alteração:

| Passo | Resultado |
|---|---|
| Bruno pergunta antes | "O auxílio home office é de R$ 150,00 por mês...", `origin: model` |
| Publicação da versão nova | `"indexed": ["home-office"]` |
| Daniela, a mesma pergunta | **R$ 150,00**, `origin: exact_cache` |
| Daniela, frase nova | R$ 200,00, `origin: model` |
| Consulta à tabela `chunks` | só o trecho novo (R$ 200,00) |

No caso da alteração o índice foi atualizado, mas a resposta derivada da versão antiga continua no cache e é servida para a pergunta já feita.

## Causa em `app/`

Duas causas, uma em cada camada de estado derivado:

1. **Índice.** A remoção apaga só a linha de `documents`, e a reindexação percorre só os documentos que existem.
   - `app/assistant/knowledge.py:64-68`: `delete_document` executa `DELETE FROM documents ...` e não toca em `chunks`.
   - `app/assistant/knowledge.py:78-103`: `reindex` lê os documentos da empresa e reindexa os novos ou alterados (o `DELETE FROM chunks` da linha 94 só roda para um documento que ainda existe). Os trechos de um `doc_id` que deixou de existir nunca são visitados e continuam em `chunks`, onde `retrieval.search` (`app/assistant/retrieval.py:4-13`) os encontra.
2. **Caches de resposta.** Publicar ou remover um documento não invalida nada do que foi derivado da base.
   - `app/assistant/main.py:104-122`: as rotas de publicação e remoção chamam só `knowledge.upsert_document`/`delete_document` e `reindex`; `answer_cache` e `semantic_cache` ficam como estavam.
   - `app/assistant/cache.py:19-50`: as entradas não guardam de que versão da base vieram e não expiram.

## Correção

- O que mudou (`app/assistant/knowledge.py`, `app/assistant/cache.py`, `app/assistant/main.py`):
  - a remoção apaga os trechos do documento na mesma transação;
  - o `reindex` apaga os trechos de documentos que não existem mais;
  - cada empresa tem uma versão da base, incrementada depois do `reindex` em toda publicação e remoção. Ela entra na chave do cache exato e no filtro do semântico, e as entradas antigas são apagadas.
- ADR: [0002, invalidação de derivados quando a base muda](../adr/0002-invalidacao-de-derivados-quando-a-base-muda.md).
- Itens da suíte, todos em `FAIL` na baseline e em `PASS` na `main`:
  - `inc03-academia-removida-pergunta-ja-feita`: cache;
  - `inc03-academia-removida-pergunta-nova`: trechos órfãos no índice;
  - `inc03-home-office-versao-nova`: versão nova substitui a anterior, inclusive para a pergunta já feita, sem trecho velho.
