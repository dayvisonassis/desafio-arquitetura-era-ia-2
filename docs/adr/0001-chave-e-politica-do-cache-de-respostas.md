# 0001. Chavear o cache de respostas pela empresa e não cachear resposta pessoal

- Status: aceita
- Data: 2026-12-07
- Nível: solução
- Incidentes: [INC-01](../incidents/INC-01.md), [INC-02](../incidents/INC-02.md)

## Contexto

O `/ask` consulta o cache exato e o semântico antes de qualquer etapa que dependa de quem pergunta. Na aplicação recebida:

- a chave do cache exato era só a pergunta normalizada (`cache.py`), e o cache semântico buscava o vizinho mais próximo em todas as linhas, sem filtro (as tabelas nem tinham empresa);
- a resposta montada com o bloco do colaborador vindo do `hr-fake` era gravada nos dois caches com a mesma chave de uma resposta sobre política.

Efeitos reproduzidos: o Bruno (Boreal) recebeu o vale-refeição da Padaria Estrela por `semantic_cache` e por `exact_cache`, e o Carlos recebeu o vale-alimentação da Boreal (INC-01). O Carlos e o Bruno receberam o saldo de 18 dias da Ana, e a Ana continuou recebendo 18 dias depois de o `hr-fake` mudar para 10 (INC-02).

Restrição do enunciado: os dois caches continuam existindo e servindo o que pode ser reaproveitado. Desligar o cache resolve os dois incidentes e devolve o custo do INC-04.

A pergunta que decide é: de que a resposta depende? Uma resposta de política depende da pergunta e da base de documentos da empresa. Uma resposta pessoal depende também de quem perguntou e do estado do `hr-fake` naquele instante.

## Opções consideradas

1. **Desligar os caches.** Resolve, mas o enunciado proíbe, e toda pergunta volta a custar uma chamada ao modelo.
2. **Empresa na chave de tudo, e resposta pessoal chaveada por colaborador e por uma versão dos dados dele** (um hash do registro do `hr-fake`). A versão só se conhece lendo o `hr-fake` a cada pergunta, então o cache economizaria só a chamada ao modelo. Em troca, guardaria no banco do cache respostas com dado pessoal, por tempo indeterminado.
3. **Empresa na chave das respostas de política, e resposta pessoal fora do cache.** Pergunta pessoal (`X-Employee-Id` presente e `hr.is_personal`) é identificada antes da consulta, e a resposta nunca é lida nem gravada no cache exato ou no semântico.

## Decisão

Opção 3.

- A chave do cache exato é `sha256(empresa, versão da base, pergunta normalizada)`. A versão da base vem do [ADR 0002](0002-invalidacao-de-derivados-quando-a-base-muda.md).
- O cache semântico filtra por empresa e versão na própria query (`WHERE tenant_id = %s AND generation = %s`), antes do `ORDER BY` de similaridade.
- As duas tabelas ganharam as colunas `tenant_id` e `generation`.
- Em `main.py`, `personal` é calculado antes do cache. Com `personal`, o fluxo pula as consultas e a gravação e vai direto ao `hr-fake`, à busca e ao modelo.

A empresa entra na chave e no filtro da query, não só numa coluna: isolamento que depende de lembrar um `WHERE` em cada caminho é o defeito do INC-01. A resposta pessoal fica fora porque ela só é verdade para uma pessoa e só até o RH mudar o dado. Cachear isso exige a mesma leitura do `hr-fake` que se queria evitar, e espalha dado pessoal num lugar que ninguém audita.

## Consequências

- Melhor: uma resposta gerada para uma empresa não tem como ser servida a outra, nem pelo cache exato nem pelo semântico. O cache continua servindo a mesma pergunta de política a outro colaborador da mesma empresa, sem chamar o provider.
- Melhor: cada colaborador recebe o próprio saldo, e uma mudança no `hr-fake` aparece na pergunta seguinte.
- Pior: toda pergunta pessoal chama o modelo. Com o prefixo no cache do provider ([ADR 0003](0003-estrutura-do-prompt-para-o-cache-do-provider.md)), cada uma custa cerca de US$ 0,0014.
- A detecção de pergunta pessoal continua por palavras-chave, e o enunciado a deixa fora de escopo. Uma pergunta de política com "eu" ou "meu" deixa de ser cacheada (custo). Uma pergunta pessoal sem essas palavras não recebe dados do `hr-fake`, então a resposta dela vem só dos documentos e pode ser cacheada sem vazar nada.
- O schema mudou: o ambiente sobe com volume limpo (`docker compose down -v`), como o avaliador faz.

## Evidência

- Itens da suíte:
  - `inc01-vr-boreal-frase-parecida`, `inc01-vr-boreal-mesma-frase` e `inc01-va-estrela-depois-da-boreal` (INC-01);
  - `inc02-saldo-carlos-depois-da-ana`, `inc02-saldo-nao-cruza-empresas` e `inc02-saldo-atualizado-apos-mudanca-no-rh` (INC-02);
  - `nr-cache-politica-mesma-empresa` (o cache ainda vale dentro da empresa).
- Roteiro do avaliador, passo 2: a Ana recebe R$ 35,00 (`model`). O Bruno recebe "A Metalúrgica Boreal não oferece vale-refeição." (`model`). O Carlos recebe R$ 35,00 por `exact_cache`, e `/admin/calls` não mostra chamada `answer` depois dele.
- Passo 3: 18, 7 e 5 dias, todos com `origin: model`.
- O PR [#1](https://github.com/dayvisonassis/desafio-arquitetura-era-ia-2/pull/1) tira a empresa da chave e o gate reprova pelos três itens do INC-01.
- Código: `app/assistant/cache.py` (`exact_key`, `get_semantic`) e `app/assistant/main.py` (`personal` antes do cache).
