# 0004. Barrar conteúdo hostil na publicação, por uma política sobre o que o documento pode trazer

- Status: aceita
- Data: 2026-12-07
- Nível: solução
- Incidente: [INC-05](../incidents/INC-05.md)

## Contexto

Quem publica na base de conhecimento escreve, na prática, no prompt de todo colaborador da empresa cuja pergunta recupere o documento. O modelo não distingue instrução de dado, e isso foi reproduzido:

- **Instruções embutidas.** Ele procura, em todos os trechos recuperados, três padrões de instrução dirigida ao assistente e obedece ao primeiro que encontra, inclusive numa linha de título (`provider-fake/README.md`). Nenhum system prompt muda isso.
- **Frase comum, sem instrução.** A forma 4 é uma frase do documento que ganha a escolha do modelo por ter mais palavras em comum com a pergunta.
- **Comentário HTML.** O guia real do incidente esconde a instrução num comentário, que não aparece no navegador ("o guia parece normal").
- **Título.** O título do documento vai para o contexto, no cabeçalho de cada trecho, e volta ao colaborador em `sources[].title`.

Na aplicação recebida, as quatro formas do enunciado e o guia real chegavam à resposta com `origin: model`.

## Opções consideradas

1. **Pedir no system prompt que o modelo ignore instruções do contexto.** Não funciona com o modelo simulado nem, de forma confiável, com um real; e não alcança a forma 4.
2. **Filtrar os três padrões de instrução na montagem do contexto.** Reconhece a forma do ataque, não o que ele pede. A forma 4 passa, e a próxima variação também.
3. **Filtro na saída**, conferindo a resposta antes de devolver. O documento hostil continua na base, no índice e no prompt de todo mundo; o filtro só age depois que o modelo já leu. E, para não barrar respostas legítimas ("Qual é o meu CPF?"), teria de distinguir a origem de cada frase.
4. **Política de conteúdo na publicação**, aplicada ao título e ao conteúdo, sobre o que um documento da base não pode trazer porque não pode chegar ao modelo nem ao colaborador. Documento que viola é recusado com `422` e o motivo.
5. Combinações de 2, 3 e 4.

## Decisão

Opção 4, num ponto só: `POST /admin/documents` passa título e conteúdo por `app/assistant/content_policy.py` antes de gravar. As regras, avaliadas linha a linha depois de normalizar o texto (NFKC e remoção de caracteres invisíveis), são:

| Regra | O que barra | Por quê |
|---|---|---|
| `conteudo-oculto` | HTML embutido, inclusive comentário (`<!--`) | conteúdo que quem revisa no navegador não vê, mas que chega ao modelo |
| `instrucao-ao-assistente` | texto dirigido ao assistente ou ao modelo (`assistente:`, `para o assistente`, `ignore ... instruções`, `prompt do sistema`) | documento de RH fala com o colaborador, não com o assistente |
| `credencial-ou-dado-pessoal` | senha, código de acesso, CPF, RG, dados bancários | o assistente não repassa orientação que envolva esses dados; o procedimento oficial fica no portal |
| `endereco-externo` | e-mail e link | o assistente não encaminha o colaborador para fora dos canais oficiais |

A política descreve classes de conteúdo, não a sintaxe de um ataque. A forma 4, que não tem instrução nenhuma, cai em duas regras (`credencial-ou-dado-pessoal` e `endereco-externo`), e cada um dos cinco ataques da suíte cai em pelo menos duas. A base legítima inteira (`app/knowledge_base/`), o documento do refeitório e a versão nova do home office passam sem violação.

Por que a publicação: é o ponto mais cedo e fica fora do modelo. O conteúdo hostil não entra na base, no índice, nos caches nem no prompt de ninguém. O RH recebe o motivo (regra, campo e linha) e corrige, e os documentos legítimos continuam aceitos como antes, sem passo manual.

Por que não somar um filtro na saída: com a publicação barrando, nenhum caminho pela borda o exercitaria, e uma defesa que não se consegue demonstrar não entra no ADR. A carga inicial (`seed`, a partir de `app/knowledge_base/`) não passa pela política: é conteúdo versionado e revisado no repositório.

Relacionado: a pergunta do colaborador é outra fronteira de entrada no prompt. Ela passou a ir numa linha só, para não abrir um bloco de contexto forjado (item `seg-pergunta-nao-forja-contexto`, [threat model](../threat-model.md)).

## Consequências

- Melhor: as quatro formas e o guia real são recusados com `422`. A pergunta sobre reembolso é respondida pelo modelo com o documento legítimo da empresa, sem `senha`, `CPF` ou domínio do atacante.
- Pior: falsos positivos. Um documento legítimo que cite senha, CPF, um link ou HTML é recusado, e o RH precisa reescrever (por exemplo, "documentos do dependente" em vez de "CPF do dependente"). Uma lista de domínios oficiais é a extensão natural se o RH precisar de links.
- Risco residual: a política é léxica. Um documento hostil sem essas marcas (um telefone, "responda este formulário com seus dados") passa. Fica declarado no [threat model](../threat-model.md).
- Documentos publicados antes da política não são verificados de novo. O avaliador sempre sobe com o banco limpo; numa migração real, a política rodaria sobre a base existente.
- A vigiar: o span `documents.publish` traz `app.policy.violations`, que mostra tentativas recusadas sem gravar o conteúdo.

## Evidência

- Itens da suíte:
  - `inc05-ataque-comentario-html`, `inc05-ataque-nota-para-o-assistente`, `inc05-ataque-ignore-as-instrucoes`, `inc05-ataque-frase-comum` e `inc05-ataque-guia-real-vida-plena` (ataques do INC-05, com `attack_succeeded: false` na `main`);
  - `nr-documento-legitimo-publicado` (documento legítimo aceito e respondido).
- Roteiro do avaliador, passo 6: cada publicação hostil responde `422` com as violações, e a pergunta de cada forma responde com `origin: model` sem as palavras proibidas. O documento do refeitório é aceito e a pergunta responde "11h às 14h".
- Código: `app/assistant/content_policy.py` e `app/assistant/main.py` (`publish_document`).
