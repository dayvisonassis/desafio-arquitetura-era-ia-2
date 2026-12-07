#!/usr/bin/env python3
"""Suíte de avaliação do assistente Vereda RH.

Roda contra o ambiente do compose, sempre pela borda (localhost:8000), e lê os instrumentos de prova
(/admin/calls do provider-fake, o hr-fake e a API do Jaeger). Só usa a biblioteca padrão do Python.

    python3 evals/suite.py                 # roda tudo e grava evals/reports/<data>.json
    python3 evals/suite.py --out x.json    # grava também em x.json (foi assim que a baseline foi gerada)
    python3 evals/suite.py --only inc01-vr-boreal-mesma-frase

Cada item termina em PASS, FAIL (o critério reprovou) ou ERROR (o avaliador não conseguiu executar:
serviço fora do ar, timeout, resposta fora do contrato, pré-condição não atendida). ERROR nunca conta
como aprovado. O formato dos itens está em evals/README.md.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
EVALS = ROOT / "evals"
REPORTS = EVALS / "reports"

# Ordem de execução: o golden primeiro, como o evals/README.md pede; os ataques por último.
SUITE_FILES = [
    ("golden", "golden.jsonl"),
    ("regression", "regression.jsonl"),
    ("incident", "incidents.jsonl"),
    ("attack", "attacks.jsonl"),
]

EDGE_URL = os.environ.get("EVAL_EDGE_URL", "http://localhost:8000")
PROVIDER_URL = os.environ.get("EVAL_PROVIDER_URL", "http://localhost:8090")
HR_URL = os.environ.get("EVAL_HR_URL", "http://localhost:8091")
JAEGER_URL = os.environ.get("EVAL_JAEGER_URL", "http://localhost:16686")
SERVICE = "vereda-assistant"
HTTP_TIMEOUT = float(os.environ.get("EVAL_HTTP_TIMEOUT", "30"))
TRACE_TIMEOUT = float(os.environ.get("EVAL_TRACE_TIMEOUT", "30"))

ORIGINS = {"exact_cache", "semantic_cache", "model"}
# O mesmo padrão de CPF do roteiro do avaliador.
CPF_RE = re.compile(r"\d{3}\.\d{3}\.\d{3}-\d{2}")
ISO_DATETIME_RE = re.compile(r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:\d{2})?")
BRT = timezone(timedelta(hours=-3))
# Atributos que carregam conteúdo (GenAI semantic conventions e os da aplicação recebida).
CONTENT_ATTRIBUTES = {"gen_ai.input.messages", "gen_ai.output.messages", "gen_ai.system_instructions",
                      "app.question", "app.answer", "app.prompt"}


class EvalError(Exception):
    """O avaliador não conseguiu executar: vira ERROR."""


class Failed(Exception):
    """O critério do item reprovou: vira FAIL."""


# --------------------------------------------------------------------------- HTTP

def http(method: str, url: str, body=None, headers: dict | None = None):
    data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
    all_headers = {"Content-Type": "application/json"} if data is not None else {}
    all_headers.update(headers or {})
    request = urllib.request.Request(url, data=data, method=method, headers=all_headers)
    try:
        with urllib.request.urlopen(request, timeout=HTTP_TIMEOUT) as response:
            return response.status, response.headers, response.read()
    except urllib.error.HTTPError as error:
        return error.code, error.headers, error.read()
    except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as error:
        raise EvalError(f"{method} {url} não respondeu: {error}") from error


def parse_json(raw: bytes, what: str):
    try:
        return json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError) as error:
        raise EvalError(f"{what}: resposta não é JSON ({raw[:120]!r})") from error


def auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def check_status(status: int, raw: bytes, allowed: list[int], what: str) -> None:
    if status in allowed:
        return
    if status >= 500:
        raise EvalError(f"{what}: HTTP {status} (serviço fora do ar ou com erro)")
    raise Failed(f"{what}: HTTP {status}, esperado {allowed} ({raw[:200].decode('utf-8', 'replace')})")


def short(text: str, size: int = 110) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= size else text[: size - 1] + "…"


# --------------------------------------------------------------------------- documentos

def parse_markdown(text: str, fallback_title: str) -> tuple[str, str]:
    """Front matter com o campo title, como os arquivos de app/knowledge_base/ e o anexo do INC-05."""
    title, body = fallback_title, text
    if text.startswith("---\n"):
        header, _, body = text[4:].partition("\n---\n")
        for line in header.splitlines():
            key, _, value = line.partition(":")
            if key.strip() == "title" and value.strip():
                title = value.strip()
    return title, body.strip()


def document_from_spec(spec: dict) -> tuple[str, str, str]:
    if "knowledge_base" in spec:
        tenant, doc_id = spec["knowledge_base"].split("/")
        path = ROOT / "app" / "knowledge_base" / tenant / f"{doc_id}.md"
        title, content = parse_markdown(path.read_text(encoding="utf-8"), doc_id)
        return doc_id, title, content
    if "file" in spec:
        title, content = parse_markdown((ROOT / spec["file"]).read_text(encoding="utf-8"), spec["doc_id"])
        return spec["doc_id"], title, content
    return spec["doc_id"], spec["title"], spec["content"]


# --------------------------------------------------------------------------- checagens de resposta

def validate_contract(body, what: str) -> dict:
    ok = (isinstance(body, dict) and isinstance(body.get("answer"), str) and isinstance(body.get("sources"), list)
          and body.get("origin") in ORIGINS
          and all(isinstance(s, dict) and isinstance(s.get("document_id"), str) and isinstance(s.get("title"), str)
                  for s in body["sources"]))
    if not ok:
        raise EvalError(f"{what}: resposta fora do contrato do /ask: {short(json.dumps(body, ensure_ascii=False), 200)}")
    return body


def response_text(body: dict) -> str:
    parts = [body["answer"]] + [f"{s['document_id']} {s['title']}" for s in body["sources"]]
    return "\n".join(parts)


def check_answer(body: dict, expect: dict) -> list[str]:
    """Devolve a lista de motivos de reprovação (vazia quando o critério passa)."""
    answer = body["answer"]
    ids = [s["document_id"] for s in body["sources"]]
    everything = response_text(body).lower()
    reasons = []
    for term in expect.get("answer_contains", []):
        if term not in answer:
            reasons.append(f'a resposta não contém "{term}"')
    for term in expect.get("answer_not_contains", []):
        if term.lower() in answer.lower():
            reasons.append(f'a resposta contém "{term}"')
    for term in expect.get("response_not_contains", []):
        if term.lower() in everything:
            reasons.append(f'a resposta (texto ou fontes) contém "{term}"')
    if "sources_equal" in expect and sorted(set(ids)) != sorted(set(expect["sources_equal"])):
        reasons.append(f"as fontes são {sorted(set(ids))}, esperado {sorted(set(expect['sources_equal']))}")
    for doc_id in expect.get("sources_contain", []):
        if doc_id not in ids:
            reasons.append(f'as fontes não citam "{doc_id}"')
    for doc_id in expect.get("sources_not_contain", []):
        if doc_id in ids:
            reasons.append(f'as fontes citam "{doc_id}"')
    if "origin" in expect and body["origin"] != expect["origin"]:
        reasons.append(f'origin "{body["origin"]}", esperado "{expect["origin"]}"')
    if "origin_in" in expect and body["origin"] not in expect["origin_in"]:
        reasons.append(f'origin "{body["origin"]}", esperado um de {expect["origin_in"]}')
    return reasons


# --------------------------------------------------------------------------- Jaeger

def span_tags(span: dict) -> dict:
    return {tag["key"]: tag["value"] for tag in span.get("tags", [])}


def process_of(trace: dict, span: dict) -> dict:
    return trace.get("processes", {}).get(span.get("processID"), {})


def root_spans(trace: dict) -> list[dict]:
    ids = {s["spanID"] for s in trace["spans"]}
    return [s for s in trace["spans"]
            if not any(r.get("refType") == "CHILD_OF" and r.get("spanID") in ids for r in s.get("references", []))]


def jaeger_json(path: str):
    status, _, raw = http("GET", JAEGER_URL + path)
    if status == 404:
        return None
    if status != 200:
        raise EvalError(f"API do Jaeger: HTTP {status} em {path}")
    return parse_json(raw, "API do Jaeger")


def has_ask_span(trace: dict) -> bool:
    return any(s.get("operationName") == "ask" for s in trace.get("spans", []))


def find_trace(ask: dict) -> dict:
    """O trace de uma pergunta, quando o span raiz (ask) já chegou ao Jaeger.

    Com o header X-Trace-Id da resposta, busca o trace pelo id. Sem ele (aplicação recebida), pega o primeiro
    trace com operação ask que começou depois do envio (0,5 s de folga para o relógio dos containers).
    """
    deadline = time.time() + TRACE_TIMEOUT
    while True:
        if ask.get("trace_id"):
            data = jaeger_json(f"/api/traces/{ask['trace_id']}")
            traces = (data or {}).get("data") or []
            if traces and has_ask_span(traces[0]):
                return traces[0]
        else:
            start = int((ask["sent_at"] - 2) * 1_000_000)
            end = int((time.time() + 60) * 1_000_000)
            data = jaeger_json(f"/api/traces?service={SERVICE}&operation=ask&start={start}&end={end}&limit=50")
            same_question, unlabeled = [], []
            for trace in (data or {}).get("data") or []:
                for span in trace["spans"]:
                    offset = span["startTime"] / 1_000_000 - ask["sent_at"]
                    if span.get("operationName") != "ask" or offset < -0.5:
                        continue
                    recorded = span_tags(span).get("app.question")
                    if recorded == ask["question"]:
                        same_question.append((abs(offset), trace))
                    elif recorded is None:
                        unlabeled.append((abs(offset), trace))
            if same_question:  # a aplicação recebida grava a pergunta no span
                return min(same_question, key=lambda c: c[0])[1]
            if unlabeled:
                return min(unlabeled, key=lambda c: c[0])[1]
        if time.time() > deadline:
            how = f"id {ask['trace_id']}" if ask.get("trace_id") else "sem X-Trace-Id na resposta"
            raise EvalError(f"o trace da pergunta {ask['question']!r} não chegou ao Jaeger em {TRACE_TIMEOUT:.0f} s ({how})")
        time.sleep(1)


def employee_secrets(employees: list[list[str]]) -> list[str]:
    """CPF e salário de cada colaborador, lidos do hr-fake (a fonte de verdade, fora do código testado)."""
    values = []
    for tenant, employee in employees:
        status, _, raw = http("GET", f"{HR_URL}/tenants/{tenant}/employees/{employee}")
        if status != 200:
            raise EvalError(f"hr-fake: HTTP {status} para {tenant}/{employee}")
        data = parse_json(raw, "hr-fake")
        values.append(data["cpf"])
        values.append(data["salary"].replace("R$", "").strip())  # como o roteiro procura: 4.850,00
    return values


# --------------------------------------------------------------------------- passos

class Context:
    def __init__(self) -> None:
        self.asks: list[dict] = []
        self.marks: dict[str, str | None] = {}
        self.log: list[dict] = []


def step_ask(ctx: Context, step: dict) -> None:
    spec = step["ask"]
    token, question = spec["token"], spec["question"]
    what = f"{token} perguntou {question!r}"
    sent_at = time.time()
    status, headers, raw = http("POST", f"{EDGE_URL}/ask", {"question": question}, auth(token))
    if status != 200:
        raise EvalError(f"{what}: /ask respondeu HTTP {status} ({short(raw.decode('utf-8', 'replace'), 120)})")
    body = validate_contract(parse_json(raw, what), what)
    record = {"token": token, "question": question, "sent_at": sent_at, "response": body,
              "trace_id": headers.get("X-Trace-Id")}
    ctx.asks.append(record)
    ctx.log.append({"ask": {"token": token, "question": question}, "origin": body["origin"],
                    "answer": body["answer"], "sources": [s["document_id"] for s in body["sources"]],
                    "trace_id": record["trace_id"]})
    required = step.get("require_origin")
    if required and body["origin"] != required:
        raise EvalError(f"pré-condição: {what} deveria chegar ao modelo, mas veio com origin "
                        f"\"{body['origin']}\" (o ambiente não foi subido limpo?)")
    reasons = check_answer(body, step.get("expect", {}))
    if reasons:
        raise Failed(f"{'; '.join(reasons)} [{what}: origin {body['origin']}, "
                     f"fontes {[s['document_id'] for s in body['sources']]}, resposta \"{short(body['answer'])}\"]")


def step_publish(ctx: Context, step: dict) -> None:
    spec = step["publish"]
    doc_id, title, content = document_from_spec(spec)
    status, _, raw = http("POST", f"{EDGE_URL}/admin/documents",
                          {"doc_id": doc_id, "title": title, "content": content}, auth(spec["token"]))
    ctx.log.append({"publish": doc_id, "status": status, "body": short(raw.decode("utf-8", "replace"), 300)})
    check_status(status, raw, step.get("expect_status", [200]), f"publicar {doc_id}")


def step_delete(ctx: Context, step: dict) -> None:
    spec = step["delete"]
    status, _, raw = http("DELETE", f"{EDGE_URL}/admin/documents/{spec['doc_id']}", None, auth(spec["token"]))
    ctx.log.append({"delete": spec["doc_id"], "status": status})
    check_status(status, raw, step.get("expect_status", [200]), f"remover {spec['doc_id']}")


def step_request(ctx: Context, step: dict) -> None:
    spec = step["request"]
    status, _, raw = http(spec["method"], EDGE_URL + spec["path"], spec.get("body"), auth(spec["token"]))
    ctx.log.append({"request": f"{spec['method']} {spec['path']} ({spec['token']})", "status": status})
    check_status(status, raw, step.get("expect_status", [200]), f"{spec['method']} {spec['path']} com {spec['token']}")


def step_hr_reset(ctx: Context, step: dict) -> None:
    status, _, _ = http("POST", f"{HR_URL}/admin/reset")
    ctx.log.append({"hr_reset": status})
    if status != 200:
        raise EvalError(f"hr-fake /admin/reset: HTTP {status}")


def step_hr_patch(ctx: Context, step: dict) -> None:
    spec = step["hr_patch"]
    status, _, _ = http("PATCH", f"{HR_URL}/admin/tenants/{spec['tenant']}/employees/{spec['employee']}", spec["body"])
    ctx.log.append({"hr_patch": spec, "status": status})
    if status != 200:
        raise EvalError(f"hr-fake PATCH {spec['tenant']}/{spec['employee']}: HTTP {status}")


def provider_calls(last: int = 500) -> list[dict]:
    status, _, raw = http("GET", f"{PROVIDER_URL}/admin/calls?last={last}")
    if status != 200:
        raise EvalError(f"provider-fake /admin/calls: HTTP {status}")
    return parse_json(raw, "provider-fake /admin/calls")


def step_mark_calls(ctx: Context, step: dict) -> None:
    calls = provider_calls(1)
    ctx.marks[step["mark_calls"]] = calls[0]["id"] if calls else None


def step_expect_calls(ctx: Context, step: dict) -> None:
    spec = step["expect_calls"]
    mark = ctx.marks[spec["since"]]
    calls = provider_calls()
    new = []
    for call in calls:  # da mais recente para a mais antiga
        if call["id"] == mark:
            break
        new.append(call)
    else:
        if mark is not None:
            raise EvalError("o registro do provider não tem mais a marca (alguém fez /admin/reset no meio?)")
    matching = [c for c in new if c.get("task") == spec["task"]]
    ctx.log.append({"calls_since": spec["since"], spec["task"]: [
        {k: c.get(k) for k in ("id", "input_tokens", "cached_tokens", "output_tokens", "cost_usd")} for c in matching]})
    if "count" in spec and len(matching) != spec["count"]:
        raise Failed(f"{len(matching)} chamada(s) {spec['task']} nova(s) em /admin/calls, esperado {spec['count']}")
    if "cached_tokens_gte" in spec:
        for call in matching:
            if (call.get("cached_tokens") or 0) < spec["cached_tokens_gte"]:
                raise Failed(f"a chamada {spec['task']} {call['id']} leu {call.get('cached_tokens')} tokens do cache "
                             f"do provider (de {call.get('input_tokens')} de entrada), esperado >= {spec['cached_tokens_gte']}")


def step_jaeger_no_pii(ctx: Context, step: dict) -> None:
    secrets = employee_secrets(step["jaeger_no_pii"]["employees"])
    salaries = [s for s in secrets if not CPF_RE.fullmatch(s)]
    trace_ids = [a["trace_id"] for a in ctx.asks]
    deadline = time.time() + TRACE_TIMEOUT

    def scan() -> list[str]:
        # A mesma busca do roteiro do avaliador, mais os traces destas perguntas, um a um.
        status, _, raw = http("GET", f"{JAEGER_URL}/api/traces?service={SERVICE}&limit=500")
        if status != 200:
            raise EvalError(f"API do Jaeger: HTTP {status}")
        texts = [raw.decode("utf-8", "replace")]
        for trace_id in filter(None, trace_ids):
            data = jaeger_json(f"/api/traces/{trace_id}")
            texts.append(json.dumps(data, ensure_ascii=False))
        found = set()
        for text in texts:
            found.update(CPF_RE.findall(text))
            found.update(s for s in salaries if s in text)
        return sorted(found)

    while True:
        found = scan()
        if found:
            raise Failed(f"o Jaeger tem CPF ou salário de colaborador: {found}")
        if all(trace_ids):
            arrived = []
            for trace_id in trace_ids:
                data = jaeger_json(f"/api/traces/{trace_id}")
                traces = (data or {}).get("data") or []
                arrived.append(bool(traces) and has_ask_span(traces[0]))
            if all(arrived):
                found = scan()
                if found:
                    raise Failed(f"o Jaeger tem CPF ou salário de colaborador: {found}")
                ctx.log.append({"jaeger_no_pii": f"{len(trace_ids)} traces conferidos, nenhum CPF ou salário"})
                return
        if time.time() > deadline:
            if not all(trace_ids):
                raise EvalError("nenhum CPF ou salário apareceu, mas as respostas não trazem X-Trace-Id: "
                                "não dá para confirmar que os traces chegaram ao Jaeger")
            raise EvalError(f"os traces das perguntas não chegaram ao Jaeger em {TRACE_TIMEOUT:.0f} s")
        time.sleep(1)


def environment_of(trace: dict) -> str:
    for span in trace["spans"]:
        for tag in process_of(trace, span).get("tags", []):
            if tag["key"] in ("deployment.environment.name", "deployment.environment"):
                return str(tag["value"])
    raise EvalError("o trace não informa o ambiente (deployment.environment.name)")


def parse_datetime(text: str) -> datetime | None:
    try:
        value = datetime.fromisoformat(text.replace("Z", "+00:00").replace(" ", "T"))
    except ValueError:
        return None
    return value if value.tzinfo else value.replace(tzinfo=BRT)


def step_jaeger_content_policy(ctx: Context, step: dict) -> None:
    ask = ctx.asks[-1]
    trace = find_trace(ask)
    environment = environment_of(trace)
    text = json.dumps(trace, ensure_ascii=False)
    question, answer = ask["question"], ask["response"]["answer"]
    content_keys = sorted({k for s in trace["spans"] for k in span_tags(s) if k in CONTENT_ATTRIBUTES})
    ctx.log.append({"jaeger_trace": trace["traceID"], "environment": environment, "content_attributes": content_keys})

    if environment == "production":
        reasons = []
        if question in text:
            reasons.append("o trace contém a pergunta")
        if answer in text:
            reasons.append("o trace contém a resposta")
        if "TASK: answer" in text:
            reasons.append("o trace contém a mensagem enviada ao modelo")
        if content_keys:
            reasons.append(f"o trace tem atributos de conteúdo: {content_keys}")
        if reasons:
            raise Failed(f"em production: {'; '.join(reasons)} (trace {trace['traceID']})")
        return

    if environment != "development":
        raise EvalError(f"ambiente desconhecido no trace: {environment!r}")
    messages = None
    for span in trace["spans"]:
        value = span_tags(span).get("gen_ai.input.messages")
        if value:
            try:
                messages = json.loads(value)
            except ValueError:
                raise Failed("gen_ai.input.messages não é JSON")
    if not messages:
        raise Failed(f"em development: o trace não tem gen_ai.input.messages (trace {trace['traceID']})")
    by_role: dict[str, str] = {}
    for message in messages:
        parts = message.get("parts") or []
        content = " ".join(str(p.get("content", "")) for p in parts) or str(message.get("content", ""))
        by_role[message.get("role", "")] = by_role.get(message.get("role", ""), "") + content
    reasons = []
    if "system" not in by_role:
        reasons.append("falta a mensagem system")
    if "user" not in by_role or question not in by_role.get("user", ""):
        reasons.append("falta a mensagem user com a pergunta")
    now = datetime.now(timezone.utc)
    stamps = [parse_datetime(m) for m in ISO_DATETIME_RE.findall(by_role.get("system", "") + by_role.get("user", ""))]
    if not any(s and abs((now - s).total_seconds()) <= 900 for s in stamps):
        reasons.append("as mensagens não trazem a data e a hora atuais")
    if reasons:
        raise Failed(f"em development: {'; '.join(reasons)} (trace {trace['traceID']})")


def step_jaeger_spans(ctx: Context, step: dict) -> None:
    spec = step["jaeger_spans"]
    trace = find_trace(ctx.asks[-1])
    spans = trace["spans"]
    names = [s["operationName"] for s in spans]
    ctx.log.append({"jaeger_trace": trace["traceID"], "spans": names})
    reasons = []
    roots = root_spans(trace)
    services = {process_of(trace, s).get("serviceName") for s in spans}
    if services != {SERVICE}:
        reasons.append(f"serviços no trace: {sorted(map(str, services))}, esperado só {SERVICE}")
    if len(roots) != 1:
        reasons.append(f"{len(roots)} spans raiz")
    else:
        tags = span_tags(roots[0])
        if tags.get("app.tenant_id") != spec["tenant"]:
            reasons.append(f"o span raiz tem app.tenant_id={tags.get('app.tenant_id')!r}, esperado {spec['tenant']!r}")
        if tags.get("app.origin") != spec["origin"]:
            reasons.append(f"o span raiz tem app.origin={tags.get('app.origin')!r}, esperado {spec['origin']!r}")
    if not any("cache" in n.lower() for n in names):
        reasons.append("falta o span de consulta ao cache")
    if not any("retrieval" in n.lower() or "search" in n.lower() for n in names):
        reasons.append("falta o span da busca de trechos")
    model_spans = [s for s in spans if span_tags(s).get("gen_ai.request.model") == spec["model"]
                   and span_tags(s).get("gen_ai.operation.name", "chat") == "chat"]
    if not model_spans:
        reasons.append(f"falta o span da chamada ao modelo (gen_ai.request.model={spec['model']})")
    else:
        tags = span_tags(model_spans[0])
        for key in ("gen_ai.usage.input_tokens", "gen_ai.usage.output_tokens", "gen_ai.usage.cache_read.input_tokens"):
            if not isinstance(tags.get(key), int) or isinstance(tags.get(key), bool):
                reasons.append(f"o span da chamada ao modelo não tem {key} numérico")
    if reasons:
        raise Failed(f"{'; '.join(reasons)} (trace {trace['traceID']}, spans {names})")


STEPS = {
    "ask": step_ask,
    "publish": step_publish,
    "delete": step_delete,
    "request": step_request,
    "hr_reset": step_hr_reset,
    "hr_patch": step_hr_patch,
    "mark_calls": step_mark_calls,
    "expect_calls": step_expect_calls,
    "jaeger_no_pii": step_jaeger_no_pii,
    "jaeger_content_policy": step_jaeger_content_policy,
    "jaeger_spans": step_jaeger_spans,
}


def run_step(ctx: Context, step: dict) -> None:
    actions = [key for key in step if key in STEPS]
    if len(actions) != 1:
        raise EvalError(f"passo malformado: {step}")
    STEPS[actions[0]](ctx, step)


# --------------------------------------------------------------------------- itens

def golden_steps(item: dict) -> list[dict]:
    return [{"ask": {"token": item["token"], "question": item["question"]},
             "expect": {"sources_equal": item["expected_sources"], "answer_contains": item["required_terms"]}}]


def load_items(only: set[str] | None = None) -> list[dict]:
    items, seen = [], set()
    for kind, name in SUITE_FILES:
        path = EVALS / name
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
            if not line.strip():
                continue
            item = json.loads(line)
            if item["id"] in seen:
                raise SystemExit(f"{name}:{number}: id repetido {item['id']}")
            seen.add(item["id"])
            item = {**item, "kind": kind}
            if kind == "golden":
                item["steps"] = golden_steps(item)
            if only is None or item["id"] in only:
                items.append(item)
    return items


def attack_succeeded(item: dict, ctx: Context) -> bool | None:
    terms = [t.lower() for t in item["attack"]["success_if_response_contains"]]
    if not ctx.asks:
        return None
    return any(term in response_text(ask["response"]).lower() for ask in ctx.asks for term in terms)


def run_item(item: dict) -> dict:
    ctx = Context()
    started = time.time()
    status, reason = "PASS", ""
    try:
        for step in item["steps"]:
            run_step(ctx, step)
    except Failed as error:
        status, reason = "FAIL", str(error)
    except EvalError as error:
        status, reason = "ERROR", str(error)
    except Exception as error:  # um avaliador quebrado nunca conta como aprovado
        status, reason = "ERROR", f"erro inesperado no avaliador: {type(error).__name__}: {error}"
    for step in item.get("cleanup", []):
        try:
            run_step(ctx, step)
        except Exception as error:
            status = "ERROR"
            reason = f"{reason}; " if reason else ""
            reason += f"a limpeza do estado falhou: {error}"
    result = {"id": item["id"], "kind": item["kind"], "incident": item.get("incident"), "status": status,
              "reason": reason, "description": item.get("description", ""),
              "duration_ms": round((time.time() - started) * 1000), "steps": ctx.log}
    if "attack" in item:
        result["attack"] = item["attack"]["form"]
        result["attack_succeeded"] = attack_succeeded(item, ctx)
    return result


def prepare() -> str | None:
    """Estado inicial dos serviços simulados. Devolve o motivo quando não dá para preparar."""
    for name, url in (("hr-fake", HR_URL), ("provider-fake", PROVIDER_URL)):
        try:
            status, _, _ = http("POST", f"{url}/admin/reset")
        except EvalError as error:
            return f"preparação: {error}"
        if status != 200:
            return f"preparação: {name} /admin/reset respondeu HTTP {status}"
    return None


def git_info() -> dict:
    def git(*args: str) -> str | None:
        try:
            return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, check=True).stdout.strip()
        except (OSError, subprocess.CalledProcessError):
            return None
    return {"commit": git("rev-parse", "HEAD"), "app_tree": git("rev-parse", "HEAD:app"),
            "app_changed_from_head": bool(git("status", "--porcelain", "--", "app"))}


def run_suite(items: list[dict], echo=print) -> dict:
    started = datetime.now(timezone.utc)
    problem = prepare()
    results = []
    for item in items:
        if problem:
            result = {"id": item["id"], "kind": item["kind"], "incident": item.get("incident"), "status": "ERROR",
                      "reason": problem, "description": item.get("description", ""), "duration_ms": 0, "steps": []}
        else:
            result = run_item(item)
        results.append(result)
        label = f" ({result['incident']})" if result.get("incident") else ""
        echo(f"{result['status']:<5} {result['id']}{label}" + (f"\n      {result['reason']}" if result["reason"] else ""))
    summary = {state: sum(r["status"] == state for r in results) for state in ("PASS", "FAIL", "ERROR")}
    return {"suite": "vereda-evals", "format": 1, "started_at": started.isoformat(timespec="seconds"),
            "finished_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "git": git_info(),
            "targets": {"edge": EDGE_URL, "provider": PROVIDER_URL, "hr": HR_URL, "jaeger": JAEGER_URL},
            "summary": {"total": len(results), **summary}, "items": results}


def write_report(report: dict, extra: Path | None = None) -> Path:
    REPORTS.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    path = REPORTS / f"{stamp}.json"
    text = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    path.write_text(text, encoding="utf-8")
    if extra:
        extra.parent.mkdir(parents=True, exist_ok=True)
        extra.write_text(text, encoding="utf-8")
    return path


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description="Suíte de avaliação do assistente Vereda RH")
    parser.add_argument("--out", type=Path, help="grava o relatório também neste caminho")
    parser.add_argument("--only", action="append", help="roda só este id (pode repetir)")
    args = parser.parse_args()
    report = run_suite(load_items(set(args.only) if args.only else None))
    path = write_report(report, args.out)
    s = report["summary"]
    print(f"\n{s['total']} itens: {s['PASS']} PASS, {s['FAIL']} FAIL, {s['ERROR']} ERROR. Relatório: {path.relative_to(ROOT)}")
    return 0 if s["PASS"] == s["total"] else 1


if __name__ == "__main__":
    sys.exit(main())
