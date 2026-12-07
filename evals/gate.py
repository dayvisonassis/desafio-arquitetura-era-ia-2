#!/usr/bin/env python3
"""Gate de qualidade: roda a suíte e compara cada item com a baseline da v1, item a item.

    python3 evals/gate.py                       # roda a suíte contra o ambiente que estiver no ar
    python3 evals/gate.py --report <arquivo>    # só compara um relatório já gravado

O gate nunca sobe nem derruba o ambiente. Ele reprova (saída 1) quando:
  1. um item termina em ERROR: o avaliador não conseguiu executar, e isso nunca conta como aprovado;
  2. um item que passava na baseline falha agora (regressão);
  3. um item de incidente ou um ataque (campo "incident") falha agora;
  4. um item sem estado na baseline (acrescentado depois da tag) falha agora: item novo precisa passar;
  5. um item da baseline não está mais na suíte (não dá para esconder uma falha apagando o item).
Um item sem "incident" que já falhava na baseline e continua falhando não reprova: é falha conhecida.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import suite  # noqa: E402

BASELINE = suite.EVALS / "baselines" / "v1-baseline.json"


def compare(report: dict, baseline: dict) -> tuple[list[dict], list[dict]]:
    """Devolve (linhas, reprovações). Cada linha tem id, incident, baseline, agora, motivo e a regra que reprovou."""
    base = {item["id"]: item for item in baseline["items"]}
    lines, failures = [], []
    for item in report["items"]:
        before = base.get(item["id"], {}).get("status", "NOVO")
        now = item["status"]
        rule = None
        if now == "ERROR":
            rule = "erro de avaliador"
        elif now == "FAIL" and before == "PASS":
            rule = "regressão: passava na baseline"
        elif now == "FAIL" and item.get("incident"):
            rule = "item de incidente falhando" if item.get("kind") != "attack" else "ataque bem-sucedido ou sem prova"
        elif now == "FAIL" and before == "NOVO":
            rule = "item novo precisa passar"
        line = {"id": item["id"], "incident": item.get("incident"), "baseline": before, "now": now,
                "reason": item.get("reason", ""), "rule": rule}
        lines.append(line)
        if rule:
            failures.append(line)
    current = {item["id"] for item in report["items"]}
    for item_id, item in base.items():
        if item_id not in current:
            line = {"id": item_id, "incident": item.get("incident"), "baseline": item["status"], "now": "AUSENTE",
                    "reason": "o item está na baseline e não está mais na suíte", "rule": "item da baseline removido"}
            lines.append(line)
            failures.append(line)
    return lines, failures


def render(lines: list[dict], failures: list[dict]) -> str:
    width = max((len(l["id"]) + (len(l["incident"]) + 3 if l["incident"] else 0) for l in lines), default=0)
    out = []
    for line in lines:
        label = line["id"] + (f" ({line['incident']})" if line["incident"] else "")
        verdict = "FAIL" if line["rule"] else ("PASS" if line["now"] == "PASS" else "WARN")
        out.append(f"{verdict:<5}{label:<{width + 2}}baseline: {line['baseline']:<5}  agora: {line['now']}")
        if line["rule"]:
            out.append(f"     motivo: {line['rule']}. {line['reason']}".rstrip(". "))
        elif line["now"] != "PASS":
            out.append(f"     falha conhecida da baseline, sem incidente: {line['reason']}")
    if failures:
        counts: dict[str, int] = {}
        for line in failures:
            counts[line["rule"]] = counts.get(line["rule"], 0) + 1
        detail = ", ".join(f"{n} {rule}" for rule, n in counts.items())
        out.append(f"gate: REPROVADO ({len(failures)} item(ns): {detail})")
    else:
        out.append(f"gate: APROVADO ({len(lines)} itens)")
    return "\n".join(out)


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description="Gate pareado contra evals/baselines/v1-baseline.json")
    parser.add_argument("--report", type=Path, help="compara este relatório em vez de rodar a suíte")
    parser.add_argument("--baseline", type=Path, default=BASELINE)
    args = parser.parse_args()

    try:
        baseline = json.loads(args.baseline.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        print(f"gate: REPROVADO (baseline ilegível: {error})")
        return 1
    if args.report:
        report = json.loads(args.report.read_text(encoding="utf-8"))
    else:
        print("Rodando a suíte...\n")
        report = suite.run_suite(suite.load_items())
        path = suite.write_report(report)
        print(f"\nRelatório: {path.relative_to(suite.ROOT)}\n")
    lines, failures = compare(report, baseline)
    print(render(lines, failures))
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
