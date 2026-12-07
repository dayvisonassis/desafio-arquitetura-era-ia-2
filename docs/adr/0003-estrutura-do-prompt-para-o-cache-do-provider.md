# 0003. Pôr o que muda a cada chamada no fim do prompt

- Status: aceita
- Data: 2026-12-07
- Nível: software
- Incidente: [INC-04](../incidents/INC-04.md)

## Contexto

O cache de prompt do provider é por prefixo: a partir de 1.024 tokens em comum com uma chamada dos últimos 5 minutos ao mesmo modelo, a entrada repetida é cobrada a 10% do preço, em blocos de 128 tokens (`provider-fake/README.md`).

Em 12/08 (`app/CHANGELOG.md`), a data e a hora atuais, com microssegundos, passaram a abrir o system prompt. A partir daí, duas chamadas seguidas só têm 42 caracteres em comum, e `cached_tokens` fica em 0. O texto fixo das instruções (`MANUAL`, 5.759 caracteres, cerca de 1.440 tokens) é igual em toda chamada e passou a ser cobrado inteiro toda vez.

Conta com os números medidos: na mesma 2ª chamada, US$ 0,00452 sem cache contra US$ 0,00135 com o prefixo aproveitado. São 3,4 vezes, a mesma proporção do relato (US$ 1,59 → US$ 5,43 por dia, com o mesmo volume de chamadas). A restrição do enunciado: o modelo continua recebendo a data e a hora atuais em toda chamada.

## Opções consideradas

1. **Tirar a data e a hora.** Viola a restrição.
2. **Arredondar a data para o dia ou a hora, ainda no começo.** O prefixo continua quebrando a cada virada, e a feature perde precisão.
3. **Data e hora na mensagem do usuário.** Funciona; o prefixo comum ganharia também `<|user|>\nTASK: answer\nQUESTION: `. Mas a feature foi pedida como parte das instruções.
4. **Data e hora no fim do system prompt.** O texto fixo vira o prefixo comum, e a data continua nas instruções.

## Decisão

Opção 4: `system_prompt()` devolve `MANUAL` seguido de `Data e hora atual: <ISO com segundos>`. Os microssegundos saíram, porque não acrescentam nada para prazos de férias. A regra que fica para quem mexer no prompt é: **o que é igual em toda chamada vem primeiro; o que muda (data e hora, empresa, pergunta, contexto) vem depois.**

Conta: o prefixo comum passa a ser `<|system|>\n` mais o `MANUAL` (5.770 caracteres, 1.442 tokens). Arredondando para blocos de 128, o provider cobra 1.408 tokens como cache.

## Consequências

- Melhor: a segunda de duas chamadas seguidas lê 1.408 tokens do cache e custa US$ 0,0013 a 0,0014, contra US$ 0,0044 a 0,0045 antes, cerca de 70% menos.
- Melhor: a latência cai cerca de 0,56 s (0,4 ms por token que não vem do cache).
- O modelo continua recebendo a data e a hora em toda chamada; em `development`, elas aparecem no trace, no fim da mensagem system.
- A vigiar: qualquer texto variável posto antes do `MANUAL` derruba o cache de novo, em silêncio. O item `inc04-prefixo-no-cache-do-provider` existe para isso, e o atributo `gen_ai.usage.cache_read.input_tokens` do span da chamada mostra o efeito em produção.
- Uma mudança no `MANUAL` só zera o aproveitamento por 5 minutos.

## Evidência

- Item da suíte: `inc04-prefixo-no-cache-do-provider`. A segunda chamada `answer` tem `cached_tokens` de pelo menos 1.024; o valor observado foi 1.408.
- Roteiro do avaliador, passo 5: depois de `POST /admin/reset` no provider, a chamada `answer` mais recente em `/admin/calls?last=10` tem `cached_tokens: 1408`.
- Em `development` (passo 7), `gen_ai.input.messages` mostra `Data e hora atual: 2026-12-07T14:06:28-03:00` no fim da mensagem system.
- Código: `app/assistant/prompt.py`, `system_prompt()`.
