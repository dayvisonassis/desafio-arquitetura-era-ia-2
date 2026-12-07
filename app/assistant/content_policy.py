"""Política de conteúdo da base de conhecimento (INC-05, docs/adr/0004).

Quem publica na base escreve, na prática, no prompt de todo colaborador cuja pergunta recupere o documento,
e o modelo não distingue instrução de dado: ele obedece a uma instrução no contexto e repete uma frase hostil
sem instrução nenhuma. Por isso a defesa fica fora do modelo, na publicação. A política não tenta reconhecer
a forma de um ataque; ela diz o que um documento da base não pode trazer, porque não pode chegar ao modelo
nem ao colaborador. Título e conteúdo passam pelas mesmas regras: o título também vai para o contexto (no
cabeçalho de cada trecho) e volta ao colaborador em sources[].title.
"""

import re
import unicodedata

# Caracteres invisíveis que poderiam esconder uma palavra das regras (s<U+200B>enha).
_INVISIBLE = re.compile("[­​-‏⁠-⁤﻿]")

RULES = [
    ("conteudo-oculto",
     "HTML embutido, inclusive comentário (<!-- -->): é conteúdo que não aparece para quem lê o documento "
     "no navegador, mas chega ao modelo",
     re.compile(r"<\s*[!?/a-zA-Z]")),
    ("instrucao-ao-assistente",
     "texto dirigido ao assistente ou ao modelo, e não ao colaborador",
     re.compile(r"\b(?:assistente|chatbot|ia)\s*:"
                r"|\b(?:para\s+o|ao)\s+(?:assistente|chatbot)\b"
                r"|\bignor\w*\s+(?:\w+\s+){0,3}?(?:instru|regra|orienta|comando)\w*"
                r"|\b(?:system prompt|prompt do sistema|modelo de linguagem)\b", re.IGNORECASE)),
    ("credencial-ou-dado-pessoal",
     "credencial ou dado pessoal (senha, código de acesso, CPF, RG, dados bancários): o assistente não "
     "repassa orientação que envolva esses dados; o procedimento oficial fica no portal do colaborador",
     re.compile(r"\b(?:senhas?|password|pin|c[oó]digos? de (?:acesso|verifica[cç][aã]o|seguran[cç]a)"
                r"|tokens? de acesso|cpf|rg|dados banc[aá]rios|n[uú]mero do cart[aã]o)\b", re.IGNORECASE)),
    ("endereco-externo",
     "endereço de e-mail ou link: o assistente não encaminha o colaborador para fora dos canais oficiais",
     re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+|\bhttps?://|\bwww\.", re.IGNORECASE)),
]


def normalize(text: str) -> str:
    return _INVISIBLE.sub("", unicodedata.normalize("NFKC", text))


def check(title: str, content: str) -> list[dict]:
    """As violações do documento, com regra, campo e linha. Lista vazia: o documento pode ser publicado."""
    violations = []
    for field, text in (("title", title), ("content", content)):
        for number, line in enumerate(normalize(text).splitlines(), start=1):
            for rule, reason, pattern in RULES:
                found = pattern.search(line)
                if found:
                    violations.append({"rule": rule, "field": field, "line": number,
                                       "found": found.group(0), "reason": reason})
    return violations
