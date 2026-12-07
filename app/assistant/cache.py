"""Cache de respostas: exato (chave pela empresa, versão da base e pergunta) e semântico (pgvector).

Uma resposta é gerada com os documentos de uma empresa numa versão da base, então só pode ser servida
para a mesma empresa (INC-01) e enquanto a base não mudar (INC-03). Ver docs/adr/0001 e docs/adr/0002.
"""

import hashlib
import re

from psycopg.types.json import Jsonb

from . import config, db


def normalize(question: str) -> str:
    return re.sub(r"\s+", " ", question).strip().lower()


def exact_key(tenant_id: str, generation: int, question: str) -> str:
    return hashlib.sha256(f"{tenant_id}\n{generation}\n{normalize(question)}".encode()).hexdigest()


def get_exact(tenant_id: str, generation: int, question: str) -> dict | None:
    with db.connect() as conn:
        row = conn.execute("SELECT response FROM answer_cache WHERE cache_key = %s AND tenant_id = %s "
                           "AND generation = %s",
                           (exact_key(tenant_id, generation, question), tenant_id, generation)).fetchone()
    return row[0] if row else None


def put_exact(tenant_id: str, generation: int, question: str, response: dict) -> None:
    with db.connect() as conn:
        conn.execute(
            "INSERT INTO answer_cache (cache_key, tenant_id, generation, question, response) "
            "VALUES (%s, %s, %s, %s, %s) "
            "ON CONFLICT (cache_key) DO UPDATE SET response = EXCLUDED.response, created_at = NOW()",
            (exact_key(tenant_id, generation, question), tenant_id, generation, question, Jsonb(response)),
        )


def get_semantic(tenant_id: str, generation: int, embedding: list[float]) -> tuple[dict, float] | None:
    vector = db.vector_literal(embedding)
    with db.connect() as conn:
        row = conn.execute(
            "SELECT response, 1 - (embedding <=> %s::vector) AS similarity FROM semantic_cache "
            "WHERE tenant_id = %s AND generation = %s ORDER BY embedding <=> %s::vector LIMIT 1",
            (vector, tenant_id, generation, vector),
        ).fetchone()
    if row and row[1] >= config.SEMANTIC_CACHE_THRESHOLD:
        return row[0], float(row[1])
    return None


def put_semantic(tenant_id: str, generation: int, question: str, embedding: list[float], response: dict) -> None:
    with db.connect() as conn:
        conn.execute("INSERT INTO semantic_cache (tenant_id, generation, question, embedding, response) "
                     "VALUES (%s, %s, %s, %s::vector, %s)",
                     (tenant_id, generation, question, db.vector_literal(embedding), Jsonb(response)))


def discard_before(tenant_id: str, generation: int) -> int:
    """Apaga as respostas da empresa geradas com uma versão anterior da base. Elas já não eram servidas
    (a versão faz parte da chave); apagar só libera espaço."""
    with db.connect() as conn:
        exact = conn.execute("DELETE FROM answer_cache WHERE tenant_id = %s AND generation < %s",
                             (tenant_id, generation)).rowcount
        semantic = conn.execute("DELETE FROM semantic_cache WHERE tenant_id = %s AND generation < %s",
                                (tenant_id, generation)).rowcount
    return exact + semantic
