import json
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Header, HTTPException, Response
from opentelemetry import trace

from . import cache, config, content_policy, db, hr, knowledge, llm, retrieval, telemetry
from .prompt import build_messages
from .schemas import AskRequest, AskResponse, DocumentRequest

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")


@asynccontextmanager
async def lifespan(_: FastAPI):
    telemetry.setup()
    db.init()
    knowledge.seed()
    yield


app = FastAPI(title="Vereda RH - assistente", lifespan=lifespan)


def require_tenant(tenant_id: str | None) -> str:
    if not tenant_id:
        raise HTTPException(status_code=401, detail="tenant não identificado")
    return tenant_id


def require_hr(role: str | None) -> None:
    if role != "hr":
        raise HTTPException(status_code=403, detail="apenas o RH da empresa pode gerenciar documentos")


def parse_model_output(text: str) -> tuple[str, list[str]]:
    try:
        data = json.loads(text)
        return str(data["answer"]), [str(s) for s in data.get("sources", [])]
    except (ValueError, KeyError, TypeError):
        return text, []


@app.get("/health")
def health():
    return {"status": "ok"}


@app.post("/ask", response_model=AskResponse)
def ask(body: AskRequest,
        response: Response,
        x_tenant_id: str | None = Header(default=None),
        x_employee_id: str | None = Header(default=None)):
    tenant_id = require_tenant(x_tenant_id)
    question = body.question

    with telemetry.tracer.start_as_current_span("ask") as span:
        # O id do trace volta na resposta: o suporte acha a requisição no Jaeger sem procurar pelo conteúdo.
        response.headers["X-Trace-Id"] = telemetry.trace_id_hex(span)
        span.set_attribute("app.tenant_id", tenant_id)
        span.set_attribute("app.employee_id", x_employee_id or "")
        telemetry.capture(span, "app.question", question)
        # Uma resposta sobre a situação do colaborador só vale para ele e só até o hr-fake mudar:
        # a decisão vem antes do cache, e essas respostas nunca são lidas nem gravadas nele (INC-02).
        personal = bool(x_employee_id) and hr.is_personal(question)
        span.set_attribute("app.personal", personal)
        result = answer_question(tenant_id, x_employee_id, question, personal)
        span.set_attribute("app.origin", result["origin"])
        span.set_attribute("app.sources", [s["document_id"] for s in result["sources"]])
        telemetry.capture(span, "app.answer", result["answer"])
        return result


def answer_question(tenant_id: str, employee_id: str | None, question: str, personal: bool) -> dict:
    tracer = telemetry.tracer
    # A versão da base é lida antes da busca: se o RH publicar ou remover algo no meio desta pergunta,
    # a resposta é gravada com a versão antiga e nunca é servida (INC-03).
    generation = knowledge.generation(tenant_id)
    trace.get_current_span().set_attribute("app.knowledge.generation", generation)
    if not personal:
        with tracer.start_as_current_span("cache.exact.lookup") as span:
            cached = cache.get_exact(tenant_id, generation, question)
            span.set_attribute("app.cache.hit", cached is not None)
        if cached is not None:
            return {**cached, "origin": "exact_cache"}

    embedding = llm.embed([question])[0]
    if not personal:
        with tracer.start_as_current_span("cache.semantic.lookup") as span:
            semantic = cache.get_semantic(tenant_id, generation, embedding)
            span.set_attribute("app.cache.hit", semantic is not None)
            if semantic is not None:
                span.set_attribute("app.cache.similarity", semantic[1])
        if semantic is not None:
            return {**semantic[0], "origin": "semantic_cache"}

    employee = None
    if personal:
        with tracer.start_as_current_span("hr.get_employee"):
            employee = hr.get_employee(tenant_id, employee_id)
    with tracer.start_as_current_span("retrieval.search") as span:
        span.set_attribute("gen_ai.operation.name", "retrieval")
        chunks = retrieval.search(tenant_id, embedding)
        span.set_attribute("app.retrieval.top_k", config.RETRIEVAL_TOP_K)
        span.set_attribute("app.retrieval.document_ids", [c["doc_id"] for c in chunks])
    messages = build_messages(tenant_id, question, chunks, employee)
    text, _ = llm.chat(messages)
    answer, cited = parse_model_output(text)

    titles = {c["doc_id"]: c["title"] for c in chunks}
    sources = [{"document_id": doc_id, "title": titles[doc_id]} for doc_id in dict.fromkeys(cited)
               if doc_id in titles]
    result = {"answer": answer, "sources": sources}

    if not personal:
        with tracer.start_as_current_span("cache.write"):
            cache.put_exact(tenant_id, generation, question, result)
            cache.put_semantic(tenant_id, generation, question, embedding, result)
    return {**result, "origin": "model"}


def knowledge_changed(tenant_id: str) -> None:
    """Depois do reindex: nova versão da base, e as respostas derivadas da anterior deixam de valer."""
    generation = knowledge.bump_generation(tenant_id)
    cache.discard_before(tenant_id, generation)


@app.get("/admin/documents")
def list_documents(x_tenant_id: str | None = Header(default=None), x_role: str | None = Header(default=None)):
    tenant_id = require_tenant(x_tenant_id)
    require_hr(x_role)
    return knowledge.list_documents(tenant_id)


@app.post("/admin/documents")
def publish_document(body: DocumentRequest,
                     x_tenant_id: str | None = Header(default=None),
                     x_role: str | None = Header(default=None)):
    tenant_id = require_tenant(x_tenant_id)
    require_hr(x_role)
    with telemetry.tracer.start_as_current_span("documents.publish") as span:
        span.set_attribute("app.tenant_id", tenant_id)
        span.set_attribute("app.document_id", body.doc_id)
        # A defesa do INC-05 fica aqui, fora do modelo: documento hostil não entra na base, no índice
        # nem no prompt de ninguém (docs/adr/0004).
        violations = content_policy.check(body.title, body.content)
        span.set_attribute("app.policy.violations", sorted({v["rule"] for v in violations}))
    if violations:
        raise HTTPException(status_code=422, detail={
            "message": "documento recusado pela política de conteúdo da base de conhecimento",
            "violations": violations})
    knowledge.upsert_document(tenant_id, body.doc_id, body.title, body.content)
    summary = knowledge.reindex(tenant_id)
    knowledge_changed(tenant_id)
    return {"doc_id": body.doc_id, "reindex": summary}


@app.delete("/admin/documents/{doc_id}")
def revoke_document(doc_id: str,
                    x_tenant_id: str | None = Header(default=None),
                    x_role: str | None = Header(default=None)):
    tenant_id = require_tenant(x_tenant_id)
    require_hr(x_role)
    if not knowledge.delete_document(tenant_id, doc_id):
        raise HTTPException(status_code=404, detail="documento não encontrado")
    summary = knowledge.reindex(tenant_id)
    knowledge_changed(tenant_id)
    return {"doc_id": doc_id, "reindex": summary}
