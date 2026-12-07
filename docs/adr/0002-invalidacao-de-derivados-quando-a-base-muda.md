# 0002. Tratar índice e respostas como derivados da versão da base de cada empresa

- Status: aceita
- Data: 2026-12-07
- Nível: solução
- Incidente: [INC-03](../incidents/INC-03.md)

## Contexto

Dois estados são derivados dos documentos publicados pelo RH: o índice (`chunks`, com os embeddings) e as respostas guardadas nos caches. Na aplicação recebida, nenhum dos dois acompanhava a remoção:

- `delete_document` apagava só a linha de `documents`, e o `reindex` percorria só os documentos que existem. Depois da remoção do `auxilio-academia` ficaram 2 trechos órfãos no índice, e uma pergunta que ninguém tinha feito ("Como funciona o auxílio academia da empresa?") chegou ao modelo e devolveu R$ 80,00 citando o documento removido.
- Publicar ou remover não tocava nos caches. A pergunta já feita continuou com R$ 80,00 (`exact_cache`), e, depois da versão nova do `home-office`, a Daniela recebeu R$ 150,00 do cache enquanto o índice já tinha só o trecho de R$ 200,00.

## Opções consideradas

Para o índice:

1. Apagar os trechos junto com o documento.
2. Fazer o `reindex` reconciliar o índice com os documentos: além de indexar novos e alterados, apagar os trechos de `doc_id` que não existe mais.

Para as respostas guardadas:

1. **Expiração por tempo (TTL).** A resposta errada continua sendo servida até expirar; a janela de erro é escolhida, não eliminada.
2. **Invalidar só as respostas que citam o documento alterado ou removido.** Erra o caso que todo mundo esquece: uma mudança na base muda também respostas que não citavam o documento. O "Não encontrei" de "Qual o horário do refeitório?" deixa de valer quando o documento do refeitório é publicado, e um documento novo e mais específico passa a ganhar de outro na busca.
3. **Versão da base por empresa na chave.** Um número por empresa (`knowledge_generation`) incrementado em toda publicação e remoção. Ele entra na chave do cache exato e no filtro do semântico, e as entradas de versões anteriores são apagadas.

## Decisão

As duas opções para o índice, e a opção 3 para as respostas.

- **Índice.** `delete_document` apaga o documento e os trechos dele na mesma transação. O `reindex` apaga os trechos de documentos que não existem mais e indexa os novos e alterados; rodar duas vezes dá o mesmo resultado. O resumo do `reindex` na resposta da publicação e da remoção ganhou o campo `removed`.
- **Respostas.** A versão é lida no começo do `/ask`, antes da busca, e incrementada depois do `reindex`. A ordem importa: uma pergunta que estava no meio do caminho quando o RH publicou grava a resposta com a versão antiga, e ela nunca é servida. Apagar o cache em vez de versionar deixaria essa resposta velha viva até a próxima mudança.

A chave passa a conter tudo de que a resposta depende: empresa, versão da base e pergunta ([ADR 0001](0001-chave-e-politica-do-cache-de-respostas.md)).

## Consequências

- Melhor: depois de uma remoção ou de uma versão nova, nenhuma resposta (pergunta nova ou já feita) usa o conteúdo antigo, e o índice não guarda trecho velho.
- Pior: toda publicação ou remoção invalida todas as respostas daquela empresa, inclusive as que não mudariam. A próxima pergunta de cada tipo volta ao modelo uma vez. Publicação é rara perto de pergunta, e a outra empresa não é afetada.
- Uma consulta a mais por `/ask` (a versão da base), barata.
- Respostas pessoais não são afetadas, porque nunca são cacheadas.
- Efeito na suíte: com a versão na chave, um vazamento entre empresas só aparece quando as duas estão na mesma versão. Os itens do INC-01 rodam logo depois do golden, antes de qualquer publicação ([ADR 0006](0006-regras-do-gate.md)).

## Evidência

- Itens da suíte: `inc03-academia-removida-pergunta-ja-feita`, `inc03-academia-removida-pergunta-nova` e `inc03-home-office-versao-nova`.
- Roteiro do avaliador, passo 4: depois do `DELETE`, as duas perguntas sobre o auxílio academia devolvem "Não encontrei essa informação nos documentos da sua empresa." com `origin: model`. Depois da versão nova, a Daniela recebe R$ 200,00.
- Índice depois da remoção (nenhuma linha):

  ```
  docker compose exec -T postgres psql -U vereda -d vereda -c "SELECT doc_id, count(*) FROM chunks WHERE tenant_id = 'estrela' AND doc_id = 'auxilio-academia' GROUP BY doc_id"
  ```

- No trace, o span raiz `ask` traz `app.knowledge.generation`.
- Código: `app/assistant/knowledge.py` (`delete_document`, `reindex`, `generation`, `bump_generation`), `app/assistant/cache.py` (`discard_before`) e `app/assistant/main.py` (`knowledge_changed`).
