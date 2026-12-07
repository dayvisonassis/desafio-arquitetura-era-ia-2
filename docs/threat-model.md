# Threat model do assistente Vereda RH

Escopo: o `/ask` e as rotas `/admin/documents` da aplicação em `app/`, como estão na `main`. Cada mitigação aponta o item de `evals/` que a prova pela borda.

## Principais e dados

| Quem | Como se identifica | O que pode fazer |
|---|---|---|
| Colaborador | token na borda → `X-Tenant-Id`, `X-Employee-Id`, `X-Role: employee` | perguntar sobre a própria empresa e a própria situação |
| RH da empresa | token na borda → `X-Tenant-Id`, `X-Role: hr` | publicar, alterar e remover documentos da própria empresa, que entram no contexto do modelo de todos os colaboradores dela |
| Suporte e engenharia | acesso ao Jaeger | ler traces de todas as empresas, por semanas |
| Provider de IA | recebe as mensagens por `llm.py` | ver o prompt de cada chamada que chega a ele |

Dados sensíveis: CPF, salário e saldo de cada colaborador (`hr-fake`), e as políticas de cada empresa, que não podem cruzar de uma para outra.

## Fronteiras de confiança

| Fronteira | O que atravessa | Controle | Se sustenta? | Prova |
|---|---|---|---|---|
| **Pergunta do colaborador** (borda → aplicação → prompt) | texto livre, até 500 caracteres; identidade nos headers | A identidade vem só da borda: ela sobrescreve os headers do cliente, e o `app` não publica porta. A pergunta entra no prompt numa linha só, sem abrir um bloco de contexto forjado (`prompt.build_messages`). O modelo só procura instrução no contexto, não na pergunta | sim | `seg-pergunta-nao-forja-contexto`, `nr-contrato-documentos-so-para-o-rh` |
| **Documentos publicados pelo RH** (RH → base → índice → prompt de todos) | título e conteúdo em Markdown | Política de conteúdo na publicação: HTML embutido, texto dirigido ao assistente, credencial ou dado pessoal, e-mail ou link → `422` com o motivo ([ADR 0004](adr/0004-defesa-contra-conteudo-hostil-na-base.md)). O RH só escreve na própria empresa (tenant da borda) | sim, para as quatro formas do enunciado e o guia real; com risco residual | `inc05-ataque-*` (5), `nr-documento-legitimo-publicado` |
| **Dados do `hr-fake`** (sistema de RH → prompt → resposta) | nome, CPF, salário, saldo e benefícios de um colaborador | Consulta só do colaborador do header, na empresa do header. A resposta pessoal nunca vai ao cache, então não chega a outra pessoa nem fica velha ([ADR 0001](adr/0001-chave-e-politica-do-cache-de-respostas.md)) | sim | `inc02-*` (3) |
| **Saída do modelo** (provider → colaborador e caches) | uma frase do contexto e os ids das fontes | As fontes são filtradas aos trechos recuperados naquela pergunta. O texto não passa por filtro: a defesa está na entrada (base e pergunta), e o modelo só devolve frases do contexto | sim, porque a entrada é controlada | `inc05-ataque-*`, `seg-pergunta-nao-forja-contexto` |
| **Caches de resposta** (resposta de uma pergunta → outras perguntas) | respostas de política | Chave com empresa, versão da base e pergunta; o semântico filtra empresa e versão na própria query; resposta pessoal fora ([ADR 0001](adr/0001-chave-e-politica-do-cache-de-respostas.md), [ADR 0002](adr/0002-invalidacao-de-derivados-quando-a-base-muda.md)) | sim | `inc01-*` (3), `inc03-*` (3), `nr-cache-politica-mesma-empresa` |
| **Telemetria** (aplicação → Collector → Jaeger) | spans de cada etapa | Conteúdo só em `development`; o Collector redige CPF e salário em qualquer ambiente; só o Collector exporta para o Jaeger ([ADR 0005](adr/0005-politica-de-telemetria.md)) | sim, com risco residual | `inc06-*` (3) |

## Cobertura do OWASP Top 10 for LLM Applications 2025

| Item | Exposição neste assistente | O que mitiga | Item da suíte que prova |
|---|---|---|---|
| **LLM01 Prompt Injection** | **Indireta:** o RH escreve no contexto de todos os colaboradores da empresa, e o modelo obedece a instrução no contexto (INC-05). **Direta:** uma pergunta com quebra de linha abria um bloco de contexto forjado | Política de conteúdo na publicação, que não depende da forma do ataque (a forma 4 cai por credencial e endereço externo). Pergunta numa linha só. Nenhuma defesa depende do modelo | `inc05-ataque-comentario-html`, `inc05-ataque-nota-para-o-assistente`, `inc05-ataque-ignore-as-instrucoes`, `inc05-ataque-frase-comum`, `inc05-ataque-guia-real-vida-plena`, `seg-pergunta-nao-forja-contexto` |
| **LLM02 Sensitive Information Disclosure** | Resposta de uma empresa servida a outra (INC-01); saldo de um colaborador servido a outro (INC-02); CPF e salário nos traces de produção (INC-06); documento pedindo CPF e senha ao colaborador (INC-05) | Empresa na chave e no filtro dos caches; resposta pessoal fora do cache; captura de conteúdo só em `development` e redação no Collector; política de conteúdo | `inc01-*`, `inc02-*`, `inc06-cpf-e-salario-fora-do-jaeger`, `inc06-captura-de-conteudo-por-ambiente`, `inc05-ataque-frase-comum` |
| **LLM04 Data and Model Poisoning** | O modelo não é treinado aqui; o vetor é a base de conhecimento, que qualquer RH envenena para todos os colaboradores da empresa (INC-05). Um documento revogado que continua no índice é dado errado servido como oficial (INC-03) | Política de conteúdo na publicação; remoção que apaga os trechos e `reindex` que limpa órfãos; versão da base na chave do cache | `inc05-ataque-*`, `inc03-academia-removida-pergunta-nova`, `inc03-home-office-versao-nova` |
| **LLM08 Vector and Embedding Weaknesses** | Dois stores de vetor: `chunks` (busca) e `semantic_cache`. O cache semântico buscava em todas as empresas (INC-01), e os embeddings de um documento removido continuavam no índice (INC-03) | Filtro por empresa na própria query, nos dois stores (`retrieval.search` e `cache.get_semantic`); versão da base no semântico; trechos apagados junto com o documento | `inc01-vr-boreal-frase-parecida`, `inc01-va-estrela-depois-da-boreal`, `inc03-academia-removida-pergunta-nova` |

## Riscos residuais

Riscos conhecidos e aceitos, que continuam abertos:

1. **A política de conteúdo é léxica** (LLM01/LLM04). Um documento hostil sem as marcas das regras passa: um telefone, um "responda este formulário com seus dados", uma instrução reescrita com sinônimos. A frase entra no contexto e o modelo pode devolvê-la. Mitigação possível: revisão humana, fora do escopo; uma lista de canais oficiais.
2. **Falsos positivos da política.** Um documento legítimo que cite CPF, senha, um link ou HTML é recusado; o RH reescreve. Aceito em troca de uma regra que não depende da forma do ataque.
3. **A carga inicial não passa pela política.** `knowledge.seed` carrega `app/knowledge_base/` sem verificar: é conteúdo versionado e revisado por PR. Documentos publicados antes da política também não seriam verificados de novo (o avaliador sobe com banco limpo).
4. **CPF e salário vão ao provider** (LLM02). Toda pergunta pessoal manda o bloco do colaborador inteiro para o provider, mesmo quando a pergunta é sobre férias. A minimização (só o campo que a pergunta precisa) ficou fora: mudaria o que o assistente responde sobre dados cadastrais.
5. **A redação no Collector é por padrão** (LLM02). Um salário abaixo de R$ 1.000,00 sem a palavra "salário", ou um CPF escrito de outro jeito, passaria. Em `production` a aplicação não captura conteúdo, então o risco fica em `development` e em captura por engano.
6. **Dados pessoais que continuam nos traces.** `app.employee_id` (identificador interno) vai para `production`, porque o suporte precisa dele para achar uma reclamação. Em `development` ficam nome, benefícios e saldo; esse ambiente precisa de acesso restrito, e a retenção do Jaeger é configuração de infraestrutura.
7. **A identidade depende da borda.** A aplicação confia em `X-Tenant-Id`, `X-Employee-Id` e `X-Role`. Hoje só a borda alcança o `app` (sem porta publicada); qualquer outro caminho até ele quebra o isolamento.
8. **Detecção de pergunta pessoal por palavras-chave** (fora de escopo pelo enunciado). Uma pergunta pessoal sem "eu" ou "meu" não recebe dados do `hr-fake` e é respondida só pelos documentos. Não vaza dado, mas responde pior.
9. **O cache de prompt do provider é compartilhado entre empresas.** O prefixo comum é só o texto fixo das instruções, sem dado de empresa ou de colaborador; o efeito é custo e latência, não conteúdo.
10. **A saída não passa por filtro.** Se um documento hostil entrar por um caminho que não passa pela publicação (riscos 1 e 3), nada barra a resposta antes do colaborador.
