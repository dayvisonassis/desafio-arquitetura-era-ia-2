# 0006. Comparar cada item da suíte com a baseline da v1, e tratar erro de avaliador como reprovação

- Status: aceita
- Data: 2026-12-07
- Nível: solução

## Contexto

Os seis incidentes responderam `200`; nenhum teria aparecido num monitoramento de erro. A suíte em `evals/` transforma cada um em item que reprova a aplicação recebida, e o gate decide se uma versão pode seguir. Ele precisa de três coisas:

- dizer **qual** item piorou, e não uma média: uma média pode subir enquanto um item crítico quebra;
- **falhar quando o próprio avaliador quebra**: com o serviço `app` parado, a borda responde `502`, e isso nunca pode virar aprovado;
- rodar onde a decisão é tomada, no PR.

A baseline (`evals/baselines/v1-baseline.json`) foi gerada na tag `v1-baseline`, com o `app/` do repositório base e um ambiente recém-subido. Ela não é regenerada.

## Opções consideradas

1. **Nota média com limiar** (por exemplo, reprovar abaixo de 0,80). Não diz o que piorou e esconde a quebra de um item crítico.
2. **Todo item precisa passar.** Simples, mas ignora a baseline: não distingue uma regressão de uma falha conhecida e não dá o estado anterior na saída.
3. **Comparação pareada, item a item, com regras explícitas**, e erro de avaliador como estado próprio.

## Decisão

Opção 3. `python3 evals/gate.py` roda a suíte, grava o relatório e compara cada item com o mesmo `id` na baseline. O gate reprova (saída 1) quando:

1. um item termina em `ERROR`: serviço fora do ar ou HTTP 5xx, timeout, resposta fora do contrato do `/ask`, trace que não chegou ao Jaeger, pré-condição não atendida ou limpeza que falhou;
2. um item que passava na baseline falha agora (regressão);
3. um item com `incident` (incidente ou ataque) falha agora;
4. um item sem estado na baseline, acrescentado depois da tag, falha agora: item novo precisa passar;
5. um item da baseline não está mais na suíte: não dá para esconder uma falha apagando o item.

Um item sem `incident` que já falhava na baseline e continua falhando é mostrado como falha conhecida e não reprova. Hoje não há nenhum: o golden e a não regressão passam na baseline.

A saída lista cada item com o estado na baseline e agora. Para cada reprovado, dá a regra e o motivo do avaliador (pergunta, origem, fontes e trecho da resposta).

**Decisões de desenho da suíte que sustentam o gate:**

- Avaliadores em código, determinísticos, só com a biblioteca padrão do Python, sem passo de instalação.
- Tudo pela borda, conferido nos instrumentos de prova (`/admin/calls`, `hr-fake`, API do Jaeger).
- O valor esperado sai do enunciado, dos relatos, de `app/knowledge_base/` e do `hr-fake`, nunca de uma resposta da própria aplicação.
- A limpeza de estado roda sempre: documento republicado a partir de `app/knowledge_base/` e `hr-fake` resetado.
- Ordem de execução: golden; incidentes, antes de qualquer publicação, para que um vazamento entre empresas apareça mesmo com a versão da base na chave ([ADR 0002](0002-invalidacao-de-derivados-quando-a-base-muda.md)); não regressão; ataques por último.
- **O gate nunca sobe nem derruba o ambiente.** Se subisse, o cenário com o `app` parado viraria um falso aprovado. O workflow sobe o ambiente antes e roda o gate depois.

## Consequências

- Melhor: um PR que desfaz uma correção reprova nomeando os itens do incidente; com o `app` parado, reprova por erro de avaliador.
- Melhor: item novo entra na suíte sem mexer na baseline e é exigido.
- A suíte assume um ambiente recém-subido (`docker compose down -v`), como o enunciado permite. Rodar de novo num ambiente usado pode virar `ERROR` de pré-condição (uma pergunta que devia chegar ao modelo veio do cache), e é bom que vire: o resultado não seria confiável.
- A baseline é fixa. A ordem dos itens mudou depois da tag (incidentes antes da não regressão); como a comparação é pelo `id`, a baseline continua valendo.
- Custo de CI: cada execução sobe o compose inteiro e roda cerca de 50 perguntas; leva poucos minutos no `ubuntu-latest`.

## Evidência

- `python3 -m unittest discover -s evals/tests`: 14 testes, um por regra (regressão, incidente, ataque, erro, item novo, item removido, falha conhecida) e pelas checagens da suíte.
- Os três cenários do passo 8 do roteiro do avaliador, rodados localmente:
  - `main`: `gate: APROVADO`, saída 0;
  - `app/` da `v1-baseline`: `gate: REPROVADO (18 item(ns): 12 item de incidente falhando, 5 ataque bem-sucedido ou sem prova, 1 item novo precisa passar)`, saída 1. O item novo é `seg-pergunta-nao-forja-contexto`, acrescentado depois da tag. O item de CPF e salário passa porque a redação no Collector continua ativa, como o enunciado prevê;
  - `docker compose stop app`: `gate: REPROVADO (34 item(ns): 34 erro de avaliador)`, saída 1.
- No GitHub Actions (`.github/workflows/gate.yml`), em todo push e pull request: execuções aprovadas na `main` e a reprovada do PR [#1](https://github.com/dayvisonassis/desafio-arquitetura-era-ia-2/pull/1), que desfaz a correção do INC-01 (links no README, seção "Gate e CI").
