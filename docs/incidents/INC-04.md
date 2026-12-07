# INC-04: o custo com IA mais que triplicou, sem nenhum erro

Relato: [`incidents/INC-04-custo-sem-erro.md`](../../incidents/INC-04-custo-sem-erro.md)

## Reprodução

Na aplicação recebida, a partir de um ambiente limpo, com o atalho `ask()` do [README](../../README.md#como-rodar):

```
docker compose down -v && docker compose up -d --build --wait
curl -s -X POST localhost:8090/admin/reset
ask tok-daniela "Qual a operadora do plano de saúde?"
ask tok-daniela "As férias coletivas são descontadas do saldo?"
curl -s "localhost:8090/admin/calls?last=10"
curl -s localhost:8090/admin/usage

# o começo do system prompt em duas montagens seguidas
docker compose exec -T app python -c "from assistant.prompt import system_prompt; print(repr(system_prompt()[:52])); print(repr(system_prompt()[:52]))"
```

## O que foi observado (2026-12-07)

As duas perguntas são diferentes e chegam ao modelo (`origin: model`). Em `/admin/calls`:

| Chamada | `input_tokens` | `cached_tokens` | `output_tokens` | `cost_usd` |
|---|---|---|---|---|
| 1ª `answer` | 1657 | 0 | 35 | 0,0044925 |
| 2ª `answer`, 1,5 s depois | 1643 | **0** | 41 | 0,0045175 |

As duas chamadas carregam o mesmo system prompt de 5.759 caracteres (cerca de 1.440 tokens), bem acima do mínimo de 1.024 tokens do cache de prompt do provider, e mesmo assim nada é aproveitado. O começo do system prompt em duas montagens seguidas:

```
'Data e hora atual: 2026-12-07T11:29:10.469395-03:00\n'
'Data e hora atual: 2026-12-07T11:29:10.469413-03:00\n'
```

O prefixo comum termina no caractere 42 (os microssegundos), muito antes dos 1.024 tokens. O cache do provider é por match de prefixo (`provider-fake/README.md`, seção "Prompt caching"): qualquer caractere diferente no começo zera o aproveitamento dali em diante.

Conta de conferência com os números acima: se o prefixo comum fosse `<|system|>\n` mais o texto fixo (5.770 caracteres, 1.442 tokens), o provider cobraria 1.408 tokens como cache (blocos de 128). A 2ª chamada custaria (235 × 2,50 + 1.408 × 0,25 + 41 × 10) / 10⁶ = US$ 0,00135, contra os US$ 0,00452 observados: 3,4 vezes mais caro. É a proporção do relato (US$ 1,59 → US$ 5,43 por dia, 3,4 vezes), com o mesmo volume de chamadas. A latência também sobe (0,4 ms por token fora do cache), o "ficou um pouco mais lento".

O `app/CHANGELOG.md` registra em 2026-08-12, o dia em que o custo saltou: "O assistente passa a receber a data e a hora atuais no início das instruções do modelo."

## Causa em `app/`

`app/assistant/prompt.py:66-68`:

```python
def system_prompt() -> str:
    now = datetime.now(BRT).isoformat()
    return f"Data e hora atual: {now}\n\n{MANUAL}"
```

O único trecho que muda a cada chamada (data e hora com microssegundos) foi posto no começo da primeira mensagem, antes do texto fixo. `build_messages` (`app/assistant/prompt.py:82-94`) põe esse system prompt na frente de tudo, então nenhuma chamada compartilha mais que cerca de 40 caracteres de prefixo com outra. Não há erro nenhum: o provider responde normalmente, só cobra tudo como entrada nova.

## Correção

- O que mudou: a data e a hora (sem microssegundos) passaram para o fim do system prompt (`app/assistant/prompt.py`). A segunda chamada seguida lê 1.408 tokens do cache do provider e custa cerca de US$ 0,0014. O modelo continua recebendo a data e a hora; em `development` elas aparecem no trace.
- ADR: [0003, estrutura do prompt para o cache do provider](../adr/0003-estrutura-do-prompt-para-o-cache-do-provider.md).
- Item da suíte: `inc04-prefixo-no-cache-do-provider` (`FAIL` na baseline com 0 tokens; `PASS` na `main` com 1.408). O span `chat gpt-fake-large` traz `gen_ai.usage.cache_read.input_tokens`, que torna o problema visível em produção.
